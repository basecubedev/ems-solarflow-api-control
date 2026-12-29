# Operating-system updates

Open **Updates**. The operating system is patched in place with `apt`,
and a major OS generation change means writing the card again. The step-by-step
guide is [Updates](../user/appliance/updates.md).

There is one update path and no mode to be in. What the page adds beside the
package list is the Appliance Manager's own package, which is updated
separately and is the one thing on this appliance that keeps a way back of its
own.

## What the check reports

The update check is read-only: it never modifies a package or a package index.

That has a consequence worth stating plainly: **an empty list is only as old as
the last refresh.** "0 security updates" means "none had been published when
the index was last refreshed". A live Pi 3B+ was found reporting an empty list
against an index nobody had touched for twenty-three days, and on another the
OS security patches could not be installed because its index was too old.

So the index is refreshed where something is about to be done with it: **every
update plan refreshes an index older than twenty hours first** (the stage reads
*refreshing index*), from the console and from the daily automatic security
updates alike. The status check itself stays read-only.

Between plans, apt keeps the index current itself. Every Raspberry Pi OS image
runs `apt-daily.timer`, and without `APT::Periodic::Update-Package-Lists` it ran
and fetched nothing: the index aged until someone planned an update. The
Appliance Manager package gives that one unit the setting, through a drop-in
(`/usr/lib/systemd/system/apt-daily.service.d/ems-appliance-manager.conf`) that
points `APT_CONFIG` at `/usr/share/ems-appliance-manager/apt-daily.conf`. The
timer then refreshes the index once a day, after the network is up and at a
randomised hour. It is the one `apt` run on this appliance that does not go
through the agent, and it only fetches the package lists: nothing is
downloaded beyond them and nothing is installed, because the image carries no
`unattended-upgrades`. Every other `apt` run keeps apt's defaults; apt reads
`/etc/apt/apt.conf.d` after `APT_CONFIG`, so `APT::Periodic::Update-Package-Lists
"0";` in a file there turns the daily refresh off again, and a Manager installed
back to an older version removes the drop-in with its own files.

The same file sets `APT::Update::Error-Mode "any"` for that unit, so a source
that could not be reached fails its refresh instead of only warning. apt then
writes its daily stamp, `/var/lib/apt/periodic/update-stamp`, only for a
refresh that reached every source, and the console's own refresh writes the
same stamp. The index age is measured from it; only an appliance that has had
neither refresh reads the age off the lists, which a partly failed refresh
moves and one that found nothing new leaves alone. A refresh run by hand, such
as `sudo apt update` over SSH, writes no stamp and does not count. A stamp
more than an hour ahead of the clock is passed over for the lists as well, and
a refresh that could not update the stamp removes it rather than leave an
older one standing.

The refresh is strict. A plan whose index cannot be refreshed is refused with
`index_refresh_failed` and apt's first error line rather than made from the old
one, and one failing source out of several is enough: while the Docker
repository does not answer, no security update is planned either, and the
daily run tries again the next day. A refresh that reached nothing leaves the
index as old as it was, so the warning below stays. A plan that a blocker
(see [Install security updates](#install-security-updates)) refuses anyway is
not refreshed for: a read-only root, a held lock or too little room on `/var`
stop apt here as they stop the install.

The index age is shown beside the counts, and an index older than seven days
raises a warning that names the number of days. **Refresh package indexes** on
the **Operating system** card, in Basic and Expert alike, refreshes it at any
time: `apt-get update --error-on=any` as a plan confirmed with **Refresh**,
refused like the repairs below while another package manager holds the lock.
apt-daily's own refresh counts as one: it holds apt's lists lock, so the plan
says so and can simply be made again a few minutes later. Should apt-daily start
between the plan and the refresh, apt refuses with its own lock message, and
the same retry applies.

| Item | Meaning |
|---|---|
| Security updates | Packages whose candidate comes from a security archive |
| Normal package updates | Everything else that is upgradable |
| Held packages | Packages pinned with `dpkg` hold |
| Kernel update | A `linux-image*` / `raspberrypi-kernel` upgrade is pending, a new versioned kernel package included: apt is asked with `--with-new-pkgs`, because every Raspberry Pi kernel bump is a new package that a plain `upgrade` keeps back, unseen and never installed. *Install all updates* installs it the same way; neither ever removes a package, so every kernel bump leaves the one before it installed — modules and initramfs, roughly 100–150 MB per flavour on the root filesystem — until it is removed by hand (`apt-get autoremove` at the console) |
| Firmware update | A `raspi-firmware` / bootloader / `firmware-*` / `rpi-eeprom` upgrade is pending |
| Reboot required | `/var/run/reboot-required` exists, with the packages that set it; or a kernel of the running flavour newer than the running one is installed (`kernel <release>`); or a file under `/boot/firmware` was written since this boot (`boot firmware`). No kernel, firmware or libc package on Debian or Raspberry Pi OS writes the marker, so the marker alone said "not required" after exactly the updates that need a restart |
| Package-manager health | dpkg consistency, and beside it whether another package manager holds a lock — apt's or dpkg's (`lock-frontend`, dpkg's own `lock`), or apt's lists lock while apt-daily refreshes. A held lock is work under way, which plans wait for, not a fault: the packages dpkg's audit lists as half-configured while it holds its lock are the run it is in |
| Update check | whether apt could list what is available; a failure is reported on its own and does not mean dpkg needs recovery |

## Install security updates

*Security* means what apt lists from the Debian security archive — an update
whose origin names `security`, such as `Debian-Security:13/stable-security`.
Nothing else is security here, however urgent: the kernel, the boot firmware
and `rpi-eeprom` come from `archive.raspberrypi.com`, `docker-ce`,
`containerd.io` and `runc` from `download.docker.com`, and neither origin
labels a release as security. Those arrive as **other updates**, are installed
only by *Install all updates*, and never by the automatic security updates —
a kernel or container-runtime fix has to be planned by hand.

That is a decision, not a gap to close later: the kernel and the firmware need
a restart and are the one update that can leave the board unbootable, and a
container-runtime upgrade restarts the Docker engine under the running EMS. So
they are named instead. While one waits, status reports
`manual_updates_pending` with the packages, the security tile says *Debian
security archive only*, the **Operating system** card lists them as
*Important, install by hand*, and **Plan all updates** is offered outside
Expert. A plan that contains `docker-ce`, `containerd.io` or another runtime
package says that the Docker engine restarts and the EMS Admin console loses
its Docker connection for a moment.

**Plan security updates** on the **Operating system** card (in Basic, under
**Details and every version**), or **Install
security updates** on the **Raspberry Pi OS** card above it and in the
Overview's quick actions, plans them. Only the packages the appliance itself
parsed out of a simulated apt run are upgraded — the browser never sends a
package name.

apt runs in a transient unit of its own, `ems-appliance-packages-<id>-<run>.service`,
and so do the package-manager repairs, outside the agent's control group. An
agent the OOM killer picks or that is restarted no longer takes dpkg with it in
the middle of a transaction; the unit runs to its end, and its output is read
back from the journal (`journalctl -u 'ems-appliance-packages-<id>-*'`). A run
that outlasts the agent's wait (an hour for an install, half an hour for a
repair) is not stopped: the operation ends *Incomplete* with
`package_unit_still_running`, and package operations, power actions, the
Manager's own install and every EMS Admin operation wait for the package lock
until the unit ends (`package_operation_active`).

No install removes a package. The plan is read from `apt-get -s upgrade`, which
never removes anything, while the security install runs `apt-get install
--only-upgrade`, which under `-y` would remove whatever a new version conflicts
with. Both scopes pass `--no-remove`, so apt refuses such an update before
`dpkg` runs: the operation fails with `package_install_failed`, its output
carries apt's reason, and nothing is installed or removed.

Before installing, the plan shows:

```text
01 Free disk space
02 dpkg state
03 apt lock state
04 any appliance operation already running
05 the package summary
06 an explicit confirmation
```

Blockers stop the confirmation: an active package-manager lock, an interrupted
dpkg run, insufficient free space — and free space that could not be measured
at all, because not knowing how much room there is is not proof that there is
enough. A filesystem with nothing left on it reads as zero, which used to be
indistinguishable from "the probe did not run" and let the update through at
exactly the worst moment: `apt` then dies inside the dpkg transaction, and the
documented repair for a broken package manager here is re-flashing.

### Installing them without being asked

`automatic_security_updates` in `/etc/ems-appliance-manager/appliance.conf` is
off by default. Turned on, `ems-appliance-auto-update.timer` runs once a day at
a randomised hour and installs the waiting **security** updates — and nothing
else: not the kernel, the firmware or the container runtime, whose origins are
never security (see above). It takes effect at the next run; no unit has to be enabled by hand.

It is a caller of the agent, not a second one beside it. The same plan, the
same blockers, the same operation lock and the same audit entry the console
produces, so a full disk, an interrupted `dpkg`, a held lock or an operator
already working on the appliance all stop it exactly as they stop a person.
That is the reason `unattended-upgrades` is not used and is not a dependency:
it would run `apt` outside every one of those gates, and a `dpkg` transaction
that dies half way here is recovered by re-flashing and restoring a backup.

Two things it never does. It never installs a full upgrade — that is an
operator's decision. And it never reboots, however plainly the updates ask for
one: the reboot is reported and left to somebody who knows whether the battery
this appliance controls can be left alone for two minutes. `ems-appliance
auto-update` runs the same thing by hand.

It waits for the install to end before it says anything, and says what apt
did: how many packages changed, whether the result now needs a restart, or
that the install failed. It used to report "installed N" the moment apt had
been started, so a failed install read as a successful one in the journal.

Every outcome, including declining, exits 0. A daily timer that leaves a failed
unit behind because the package manager was busy teaches an operator to stop
reading it; what happened is in the journal and in the operation record.

A day with nothing to install leaves no operation behind and is audited as
`nothing_to_do`, and a run its blockers stopped is acknowledged as it is
cancelled. Each quiet day used to leave a cancelled banner to click away and a
`failure` in the audit log, and pushed one of the operator's own operations out
of the fifty the store keeps.

During installation the operation reports its stage, captures bounded output and
prevents a second package operation. Afterwards it runs a dpkg consistency
check, detects the reboot requirement, reports the changed package count and
shows failures explicitly.

apt's output stays in the operation's own record and leaves the lists the
console polls every two seconds: at up to 256 KiB a record, a few
unacknowledged updates took those answers past the 8 MiB the web service
accepts from the agent, and the banner and the status page stopped updating.

## Install all updates (Expert mode)

Expert mode adds **Plan all updates**. It uses the same plan, confirmation and
verification path.

Either install puts on exactly what its plan showed. The plan records each
package with its version, and before apt runs the offer is read again: if the
index changed in between — `apt-daily` refreshes it twice a day — the install is
refused with `updates_changed_since_plan`, and a new plan shows what would now
be installed. *Install all updates* used to run whatever the index offered at
Confirm, a kernel the operator never saw included.

## Package-manager recovery (Expert mode)

**Package-manager recovery** on **Updates** is always shown in Expert, and in
Basic when the check failed or the package manager needs recovery. Two
strictly defined actions, each a plan confirmed with **Run repair**, beside
**Refresh package indexes** on the card above:

| Action | What it runs |
|---|---|
| **Complete pending configuration** | `dpkg --force-confold --configure -a` |
| **Repair dependencies** | `apt-get -y --no-remove -o Dpkg::Options::=--force-confold -f install` |

`--force-confold` keeps a configuration file you edited, as every install does;
without it the repair stopped at dpkg's question with nobody to answer it. A
dependency repair never removes a package: its plan asks apt first what it
would do and refuses with `repair_would_remove_packages`, naming them, when the
only repair apt knows is a removal — one of them may be the Manager itself,
whose removal stops the agent running the repair. Such a repair belongs at the
console, where you decide what goes.

There are no free-form apt arguments. **A real active package-manager lock is
never removed** — the operation refuses with `package_lock_held` and asks you to
wait for the other package manager to finish.

## Major OS upgrades

Unattended distribution upgrades (for example Bookworm → Trixie) are
deliberately not supported. For a major OS generation change:

1. Create or export an EMS backup (EMS Admin Console).
2. Flash the new supported appliance image.
3. Restore the EMS backup.

## Updating the Appliance Manager itself

The Appliance Manager is the package this console runs from. `apt` does not
offer it, because it is not in any Debian archive this appliance trusts, so it
is updated here and nowhere else.

**Updates → Appliance Manager package** is where it is updated, and only there.
Installing a package and going back to the kept one both need a session that
signed in with the password the Appliance Manager confirmed; a password set
elsewhere is confirmed once under **Settings** first. An older package may not
ask for it, so installing one is guarded like SSH itself; see
[security-model.md](security-model.md#what-a-rewritten-file-cannot-open).

Where the packages come from is
[manager-releases.md](manager-releases.md): each version is published at its own
release tag, and one index — at a tag that never moves — names every version
that was ever published, oldest included. That the old ones stay listed is not
tidiness; it is what makes the paragraph below true.

### What happens, in order

1. The configured index (`manager_index_url` in `appliance.conf`) is fetched.
   Nothing in it is trusted: an entry may name a candidate and three `https`
   URLs, and that is all it is allowed to decide. An `http://` or malformed
   URL is refused, never upgraded, and the card says so — *Package index is
   not https*, or the index as unreadable with the reason — rather than that
   no index is configured.
2. The manifest and its detached signature are fetched, and the signature is
   verified against the keyring the appliance already ships. One trust anchor,
   root-owned, and never reachable from a request.
3. Only then is the manifest read as an authority: what the package is called,
   how large it is and what it must hash to.
4. The package is downloaded under exactly that declared size and hashed
   against the verified manifest.
5. Everything that can refuse has now refused: signature, digest, architecture,
   whether that package's manager can read the state already on this
   appliance's disk, and whether another `apt` or `dpkg` run holds the package
   lock (`package_lock_held`) -- the plan says so, and an execution confirmed
   before the lock was taken stages nothing. Refusals happen here, before dpkg
   runs, while the code deciding is still the code that started. The plan also
   names the installation checks the appliance already fails, because the
   package's postinst ends in the same checks: a host condition that fails one
   — a degraded backup export was the case on a Pi 3B+ — stops the install and
   the revert to the package before it alike. That is a warning, not a refusal,
   because the package on offer may be the one that fixes it.
6. The running package is retained as `previous.deb`, and the request names it
   as what the installer puts back if `dpkg` refuses the new one. A reinstall
   of the running package itself has nothing to fall back to: the kept package
   is then the release before it, and putting that on silently is what a
   failed reinstall used to do. The plan says so, the installer reports
   `install_failed`, and the deadline has no way back to offer.
7. A deadline is armed — see below.
8. `dpkg` runs from its own systemd unit, not from the agent. The package's own
   postinst restarts the agent and the web service, so the console is briefly
   unreachable. That is expected. A lock another `apt` run takes in between is
   waited out for up to five minutes; if it never comes free, nothing is
   installed, nothing is put back, the deadline is retired and **Last install**
   says the install did not start (`not_started`). The kept packages have
   already rotated by then: the running package is the way back, and the one
   kept before it is gone.

### Going backwards is not an error

The same control installs an older package as readily as a newer one, and the
plan says which direction it moves. This is deliberate: reinstalling the
previous package is the whole recovery. Refusing a downgrade would take it
away.

What *is* refused is a package whose manager could not read the state already
written on this appliance — which is the question a version comparison was never
able to answer.

### What happens when it fails

**Doing nothing does not confirm an install here.** An appliance that cannot
answer must end up back where it was, and a deadline is what makes silence mean
that rather than mean consent.

A repeating timer asks, once a minute, whether dpkg calls the manager
*installed* at the version the install promised, whether the agent and the web
service are running, and whether the web service listens on its port. Both
halves of the first question matter: dpkg reports a version for a package it
unpacked and never configured, and for one it has only config files left for,
and those are the states this exists to catch. One healthy answer does not
confirm the install: a second tick has to find the same two processes (by
systemd's invocation id and restart count), because a unit that restarts every
few seconds reads *running* at almost any single look. A healthy answer at the
very end of the window gets up to two more ticks to prove it stays up rather
than being reverted. That gate is narrow and is not a functional test of the
manager.

No tick is spent while the install unit is still running: nothing can be known
about a package dpkg is still unpacking, and the first tick used to fire the
moment the deadline was armed — before the install had started — which
confirmed a reinstall of the running version without judging it. Each tick that
waits also moves the end of the window to a whole window from then, and writes
that end into a file beside the deadline record, which the console reads too;
the record itself is never rewritten, because the installer may be retiring it
on the same tick. The install unit's own timeout bounds the wait.

The window is measured in those ticks as much as on the clock: fifteen checks
a minute apart, and a reboot inside the window does not restart the count. The
board has no real-time clock, so a reboot restores a stale time and a window
measured on that clock alone stretched by however far the clock was behind,
with the console locked for all of it. Whichever runs out first — the clock or
the ticks — ends the window; time the appliance spent powered off no longer
counts against it.

| Outcome | What the appliance does |
|---|---|
| The gate passes | The deadline is retired and the install stands. |
| The gate has not passed when the deadline expires | `previous.deb` is installed again, and the console reports **Put back** (`reverted`) under **Last install**. |
| There is no `previous.deb` | The console reports **Nothing to go back to** (`revert_unavailable`), and the appliance is left to a person. |
| `dpkg` refuses the previous package too | The next tick tries again, up to five times, and only then does the console report **Going back failed** (`revert_failed`). An attempt is counted before `dpkg` runs, so one the reverter's own timeout kills still counts. |
| The installer already put `previous.deb` back | It records **Put back** (`reverted`) itself and retires the deadline, which would otherwise have reinstalled the same package a second time when the window ran out. |
| The deadline record cannot be read by the reverter | Nothing is installed. The record is retired, the console reports **Nothing to go back to** (`revert_unavailable`), and the appliance is left to a person. A record the *console* cannot read, but the reverter can, holds Install and Revert shut until the reverter retires it. |

The retries are there because the commonest reason dpkg refuses is a frontend
lock another `apt` run holds — often the operator repairing the package manager
the console just told them to repair. Settling at the first refusal would spend
the only automatic way back on a condition that clears itself a minute later.

The reverter is a copy taken out of the *outgoing* package before anything is
unpacked, so the code deciding keep-or-undo is not code the install brought with
it. It goes back to the archive the deadline kept, checked by digest rather than
by the name of the slot: `previous.deb` is rewritten by every install, so a
deadline that trusted the path alone could be made to reinstall the very package
it was armed to undo.

While a deadline is armed and has not been judged, the appliance refuses a
second install or revert -- the console showed both buttons disabled, but only
the browser was enforcing it, and each acceptance rotated the archive that
deadline would restore out of the way-back slot and overwrote the deadline
itself. Once the window has run out without a verdict both become available
again, which is deliberate: taking them away on a board whose only alternative
is a keyboard would be the failure the deadline exists to prevent.

The retained record is read against the version `dpkg` holds, and corrected
when the agent starts and before an install or revert is planned or executed.
`prepare` names the incoming package as current before `dpkg` runs, and the
paths that can undo or refuse it -- the installer's own fallback, the armed
reverter, a postinst that fails and a fallback that fails as well -- run
without Python and cannot amend the record. So the record went on naming the
package `dpkg` never configured as the current one, and the next update rotated
*that* into the way-back slot and deleted the package that had run. A Pi 3B+
was left keeping 0.4.0, whose postinst failed on it, as the way back from
0.4.1. When `dpkg` holds the kept previous package, that one becomes current
and nothing is kept behind it; when it holds neither, nothing is offered as a
way back. Reading the status never writes the record: the page polls it while
an install executes, and a correction between staging and arming copied one
archive over another. `ems-appliance rollback-manager` makes the same
correction first, so it no longer reinstalls the package `dpkg` already holds.

An install whose unit systemd would not start is taken back before the console
hears of the failure. The request is removed, so a start systemd still carries
out finds nothing to install; the retained record names the running package as
current again, and keeps the package a revert was putting back so the revert
can be tried again; and the deadline is retired, because there is no install
for it to judge. It used to stay armed: Install and Revert were refused for the
whole window, and at its end the running package was installed over itself.
The deadline stays armed when the agent cannot show that nothing runs -- the
unit is reported starting or running, or it has written a result for the
request -- because systemctl can report a failure for a job it did start. An
install whose deadline could not be armed is taken back the same way.

Execution is bound to the release the plan showed, by digest and by version,
not merely to its release id: the index is read again at confirmation time, and
an asset republished under the same id would otherwise install a different
package than the one that was agreed to.

An install offering the package already current keeps the way back it has rather
than rotating it away — both slots holding one package is a revert that leads
nowhere, and the console stops offering it.

The deadline is software rather than firmware, and what that is worth is
written down rather than glossed:
[adr/manager-self-update.md](adr/manager-self-update.md).

### What it does not cover

`previous.deb` covers the Appliance Manager. It does not cover the kernel, the
firmware or the operating system — see
[console-recovery.md](console-recovery.md).

## Reboot and shutdown

**Overview → Power** offers *Restart Raspberry Pi* and *Shut down*, so a
board can be restarted or switched off cleanly without a login on its console.
Before either, the plan shows the EMS and Admin state and says what stops: the
EMS no longer controls the devices, and the dashboard, the Admin console and
the appliance page are unreachable until the board is back. A shut-down
Raspberry Pi does not start again by itself; the plan says so, and that its
power supply has to be disconnected and connected again (a Raspberry Pi 5 also
starts on its power button).

The confirmation is refused, and Confirm checks again, while

- a package installation holds the package manager's lock (an OS update from
  this page or an `apt` run over SSH), with `package_operation_active`;
- the Admin console is replacing itself through System Build, Guided Upgrade
  or a guided setup, with `admin_transition_in_flight`. An expired or
  unreadable record of that, or an Admin deployment that cannot be read, does
  not refuse it: that is the wedged state a restart is for
  ([admin-recovery.md](admin-recovery.md));
- another appliance operation, such as an Admin or Appliance Manager update, is
  planned or running: one operation at a time.

A backup restore or an InfluxDB upgrade running in the Admin console is not
visible to the appliance and does not refuse them: wait for it to finish
before restarting. Both are written to the audit log like every other
operation. After a reboot request the page shows a reconnect screen and checks
periodically whether the appliance is reachable again.

## From the console

```bash
sudo ems-appliance status        # includes the security-update count and reboot flag
```

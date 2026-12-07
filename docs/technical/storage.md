# Storage: Where the EMS Writes

The EMS writes to four places, its write targets. On a system that runs from
an SD card, where every write wears the card, each can go to the storage that
suits it: the live files the running EMS keeps rewriting to RAM, the rest to the card, a USB
drive or any other mount point. `config.json`'s `storage` section names one
path per target; it is an installation setting, read at the next EMS start.

| Target | Key | Default | Written | A reboot in RAM loses |
| --- | --- | --- | --- | --- |
| Live files | `storage.live_dir` | `live/` beside the runtime state | every cycle (5 s): `control-status.json`, and `zendure-mqtt-status.json` with MQTT; `forecast-status.json` when the forecast or its state changes | nothing: the running EMS writes them again, the forecast's once it has issued one |
| Runtime state | `storage.runtime_state_path` | `data/runtime-state.json` | when a value changes: `runtime-state.json` and its last good copy, `schedules.json` beside it; `pv-input-watch.json` beside it at most every 10 minutes; `frost-trace.jsonl` beside it while a device is cold or reports its battery too cold, heating or in error: on a change, every 10 minutes and for every write over the local API (up to one a cycle), at most 2 MB plus one older file | the operating values, the schedules, the PV input hints and the frost trace |
| Dashboard history | `storage.history_database_path` | `data/ems_dashboard.sqlite` | every `dashboard.write_interval_seconds` (5 s); by far the largest writer | the dashboard history and the daily energy statistics |
| EMS state database | `storage.state_database_path` | `data/ems_state.sqlite` | rarely | the winter step and the full-charge assist progress |

A path is as written; a relative one is resolved against the installation
(the directory holding `config/` and `data/`). Measured on a PC with two
inverters (2026-11-27): about 100 KB a minute without the dashboard, about
1.2 MB a minute with it. Not yet measured on a Raspberry Pi.

Not storage targets: `config.json` and the dashboard password
(`dashboard.auth_file`) change only when an operator saves them; backups go
to `data/backups/` or where `emsctl backup create --output-dir` puts them;
the log goes to standard output, so its writes are the service manager's
(`Storage=volatile` in `journald.conf` keeps the journal in RAM) or Docker's
log driver; InfluxDB, where it runs, keeps its own files.

## Putting the live files in RAM

Mount a RAM disk (tmpfs) with a size on the live directory, or name a
directory on one ([RAM is the memory the system runs in](#ram-is-the-memory-the-system-runs-in)).
The directory is set in the Admin console (**Settings › Expert › Storage ›
Live files directory**), with `emsctl set storage.live_dir <directory>`
(`emsctl set storage.live_dir -` returns to the default) or in
`emsctl config init`; it takes effect at the next EMS start. The Admin console
names a directory outside `data/` before it saves one, since it cannot read
the live files there:

```json
"storage": {
  "live_dir": "/run/ems-live"
}
```

Native, the simplest is the default directory with a tmpfs over it, owned
by the user the EMS runs as, in `/etc/fstab` (here an installation in
`/home/pi/ems-solarflow-api-control` run as `pi`):

```text
tmpfs  /home/pi/ems-solarflow-api-control/data/live  tmpfs  size=16m,mode=0755,uid=pi,gid=pi,nosuid,nodev,noexec  0  0
```

With Docker the containers see the host's `data/` directory, so the same
host mount works for the EMS container and the Admin console alike; mount it
before Docker starts. A `tmpfs:` entry in the compose file would hide the
live files from the Admin console, which reads them to show what the running
EMS does. For the same reason the `/run/ems-live` example above is for a
native installation: with Docker keep the live directory inside `data/`
([Docker sees only `config/` and `data/`](#docker-sees-only-config-and-data)).

The Raspberry Pi appliance does not set this up yet: a mount below the data
directory needs a mount point the EMS user cannot replace, which is planned
with a measurement on a Pi.

## RAM is the memory the system runs in

A RAM disk takes its pages from the same memory the EMS, the dashboard, the
Admin console and InfluxDB run in. Mounted without `size=`, a tmpfs may grow to
half the memory. On a board with 1 or 2 GB a large file there pushes the
system into swap, slows it down and can stop it; a full RAM disk with a size,
by contrast, only refuses its next write.

| What | Size, roughly | In RAM on a 1 or 2 GB board |
| --- | --- | --- |
| Live files | about 10 KB, about 50 KB with the forecast | yes, on a RAM disk with `size=16m` |
| EMS process | about 55 MB, flat after two minutes | (it runs there anyway) |
| Dashboard history | about 50 MB a day with two inverters, so about 100 MB with the default `dashboard.history_hours` of 48 | no: a USB drive spares the card instead |
| Runtime state, EMS state database | a few KB to a few hundred KB, and up to 4 MB of frost trace | no: a reboot loses them |

Rough values from short runs on a PC (2026-12-01: the dashboard database grew
from 77 to 151 KB in two minutes with two inverters; a development database
reached 110 MB), not yet measured on a Raspberry Pi.

At every start, and in `emsctl diagnose`, the EMS says how much memory is
available and how much swap is in use, and warns:

- `storage_ram_unbounded` for a RAM disk holding a write target that may
  grow past a quarter of the memory: give it a size;
- `storage_ram_full` for one that is 80 % full;
- `memory_low` when less than a tenth of the memory, or less than 150 MB, is
  available, whatever the storage.

## Keeping the rest on persistent storage

The runtime state, the dashboard history and the EMS state database must
survive a reboot. To spare the SD card, put the dashboard history, the
largest writer, on a USB drive:

```json
"storage": {
  "history_database_path": "/mnt/usb/ems_dashboard.sqlite"
}
```

A longer `dashboard.write_interval_seconds` writes it less often, at the
cost of a coarser recent history. Move an existing database only while the
EMS is stopped, and copy it to the new path first, or the dashboard starts
an empty one.

At every start the EMS logs where each target goes (`event=storage_paths`).
A target that must survive a reboot but is written to RAM (tmpfs or ramfs)
gets a warning that names what a reboot loses (`event=storage_volatile`),
and so does `emsctl diagnose` (`storage_volatile` in its data section). The
EMS still starts: a RAM disk can be deliberate, for a test or a setup that
restores its files at boot. Putting the whole `data/` directory in RAM loses
the operating values and the schedules at every reboot.

### Docker sees only `config/` and `data/`

The EMS's compose file mounts only `config/` and `data/` into its container;
the Admin console sees the installation directory. A path outside `data/`,
such as `/mnt/usb/ems_dashboard.sqlite` or `/run/ems-live`, is then a
directory inside the EMS container: neither the USB drive nor RAM, unseen by
the Admin console, and lost whenever the container is recreated, as an
update does. With Docker, mount the drive on the host below `data/` (for
example `data/usb`) before Docker starts, and name the path there
(`data/usb/ems_dashboard.sqlite`): a drive mounted while the container runs
stays unseen inside it, and the EMS writes to the SD card under the mount
point.

## Older configs

Releases before the `storage` section kept three of these paths elsewhere:
`system.runtime_state_path`, `dashboard.database_path` and
`battery_full_charge_assist.state_database_path`. A config that still names
one there runs it as if it named it in `storage`; where both name one, the
`storage` one runs. The config upgrade moves them into `storage` and never
replaces a path a config names with the default; `emsctl config upgrade
--dry-run` lists each move. Like `system.runtime_state_path` before it,
`storage.runtime_state_path` is never added by the upgrade: a config without
it runs `data/runtime-state.json`, and the start can still move a runtime
state a release before v0.11.0 kept beside the installation.

A live start removes the live files an EMS wrote where it no longer writes
them (`event=legacy_live_files_removed`): the control snapshot beside the
runtime state or in the installation root, the MQTT status in `data/`, and
all three live files, the forecast's state among them, in the default `live/`
directory once `storage.live_dir` names another.
A file in a live directory named before stays; on a RAM disk the next
reboot clears it.

A release before this one reads only the older keys. Going back to one with
a path of your own in `storage`, put that path back under its older key
first, or that release runs the default and finds the runtime state or the
history empty there.

The live files used to lie beside the runtime state (`control-status.json`)
and in `data/` (`zendure-mqtt-status.json`). Readers take those while they
are the newer ones, as an older EMS writes them, and the first live start of
this release removes them, so an older reader never takes a stale one; it
removes only files an EMS wrote, by their content.

Where the dashboard is switched off, the dashboard history is not written,
and the start log and diagnose leave it out of their warnings.

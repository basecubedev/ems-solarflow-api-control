# Admin Console: Backup / restore

The **Backups** page of the Admin Console (see
[admin-maintenance.md](admin-maintenance.md)) is a preview-first workflow for
creating, inspecting and restoring backups. It belongs to an existing system —
not to the guided setup, although the assistant's **Restore a backup** leads
here on a fresh host too. The step-by-step guide with screenshots is
[Backup and restore](admin/backup-restore.md).

The Admin Console is orchestration/UI only. It never invents a new backup format:
every archive is a normal EMS backup archive created and read through the EMS Core
helpers (the same ones behind `emsctl.py backup`, documented in
[../backup-restore.md](../technical/backup-restore.md)). A **backup set** is optional Admin
metadata that groups existing EMS archives (config + databases, plus bundled
InfluxDB when supported) — it is not a new artifact.

## Backup types

- **Settings only** (config) — `config.json`, runtime state, the dashboard
  auth/cert/key files, the built-in MQTT broker and MQTT mapping settings, and
  the saved MQTT passwords with the key that decrypts them (plus the bundled
  InfluxDB secret when applicable). Devices on the built-in broker keep their
  password across a restore, also onto a re-flashed card.
- **Local databases** — consistent snapshots of the local SQLite databases.
- **Analytics data** (InfluxDB) — bundled InfluxDB data, offered when bundled
  InfluxDB is enabled, and also when it is switched off but still running with
  its data. Disabled InfluxDB that is stopped or has no data, or external
  InfluxDB, is greyed out with a clear note, not an error.
- **Everything** (system set) — a grouped backup that contains config +
  databases (+ bundled InfluxDB when supported). The set is Admin metadata that
  references the normal EMS archives; the list shows it as **System backup**
  with **Complete**, **Without analytics** or **Incomplete**.

Every created backup is verified before the job reports success: the archive
must exist inside the backup directory, be non-empty, have a readable manifest
of the requested type, and pass its internal checksums.

## Where backups live

The actual backup archives live in the EMS backup directory, `data/backups/`, by
default. The Admin Console keeps only its own metadata under `data/admin/`.

| Path | What it holds |
| --- | --- |
| `data/backups/` | EMS backup archives (the real `.tar.gz` / `.tar.gz.enc` files) |
| `data/admin/` | Admin Console state, temporary files, logs and backup-set metadata |

Admin backup-set metadata lives under `data/admin/backups/sets/`; the archives it
references still live in `data/backups/`. The **Backups** card warns if the
backup directory is outside the install root or if archives are locked
(encrypted) or invalid.

The backup directory is inside the EMS install root — this keeps archived paths
resolvable, but it does not put backups out of harm's way. By default backups
live under `data/backups/`. If you manually delete `data/`, you also delete
local backups. Export important backups before a manual reset.

## What the Admin Console can restore

Admin Console restore supports **config**, **database** and **bundled InfluxDB**
archives.

Config and database archives are restored directly through the EMS backup core
(the generic file restore path). **Bundled InfluxDB** archives are different:
InfluxDB has a dedicated restore flow that must never be pushed through the
generic file restore path. The Admin Console does not reimplement it — it
**orchestrates the existing EMS CLI restore flow** (`emsctl.py backup restore`,
see [../backup-restore.md](../technical/backup-restore.md)) instead. Admin runs the
EMS CLI in the current EMS context (the running EMS container, or a one-off
compose container) and lets the EMS CLI own the InfluxDB restore and its
rollback.

- **External InfluxDB** is not covered by EMS backup/restore. Only bundled
  InfluxDB can be backed up and restored; an external InfluxDB restore is
  rejected with a clear message.
- **Restore is replace-style.** A bundled InfluxDB restore replaces the current
  bundled analytics data (`--on-conflict replace`).
- **Preview and confirmation are required.** The preview runs the EMS CLI
  dry-run (`emsctl.py backup restore … --dry-run`); if it fails, the plan is
  blocked and the EMS CLI error is shown. Nothing is restored until you
  explicitly confirm.
- **Rollback is enabled by default.** When rollback is selected, Admin passes
  `--rollback` and the EMS CLI creates and owns the InfluxDB rollback backup
  before restoring. Selecting "no rollback" passes `--no-rollback`. Admin never
  copies InfluxDB files to build its own rollback.
- **Encrypted InfluxDB archives** are restored by entering the backup password;
  Admin feeds it to the EMS CLI over stdin for that one command and never logs
  or persists it. If the password cannot be handled safely the restore is
  blocked with a clear message.

A **system set** that contains config + databases + a bundled InfluxDB member is
no longer blocked as a whole. Each member is restored through the right path:
config and databases through the generic restore path, and the InfluxDB member
through the EMS CLI restore flow. The InfluxDB member is applied last. If the
InfluxDB dry-run preview fails, the whole system-set restore is blocked rather
than silently skipping the member.

## Restore is preview-first

**Preview-first** means a restore always starts with a **preview** (a dry run).
The preview reports, per file, whether the restore would create a new file,
replace a conflicting file, or skip an identical file, and blocks up front on
invalid checksums. No files are written during a preview.

**Replace-on-conflict**: because a restore normally replaces the current state
with the backup state, Admin Console restore treats differing files as replace
candidates. The preview lists those files and counts them under **Files
replaced**.
Nothing is written until you explicitly confirm the restore with **Restore
now**. The lower-level EMS
restore tooling (`emsctl.py backup`, see
[../backup-restore.md](../technical/backup-restore.md)) still supports stricter conflict
policies for CLI/advanced workflows.

## Rollback and automatic rollback

- A **rollback backup** of the current state is created before any file is
  written (**Back up the current state first**). This is on by default. If the rollback backup cannot be created, the
  restore does not start.
- **Automatic rollback** (**Undo it automatically if a check fails**, on by
  default for config/database restores) undoes the
  restore if a post-restore check fails, returning the system to its
  pre-restore state. Files the restore added are removed again; one that was
  changed since, or a database that is already in use, is left in place and
  named in the step with the reason. If
  the automatic rollback itself fails, the job reports
  that manual recovery is required and names the rollback archive.
- For **bundled InfluxDB** the rollback is owned by the EMS CLI: Admin passes
  `--rollback`/`--no-rollback` and the EMS CLI creates the InfluxDB rollback and
  restores it if the InfluxDB restore fails. Admin never rolls InfluxDB back by
  copying files.

## Encrypted backups

The Admin Console does **not yet create** encrypted backups: the backups it
creates are unencrypted, and they contain credentials (config, password file,
certificates, the saved MQTT passwords). Create an encrypted backup on the EMS host instead:

```bash
docker compose exec ems python3 emsctl.py backup create --password
```

The Admin Console reads encrypted backups. They appear **locked** in the list
and details until you supply the password. Inspecting or restoring an encrypted
backup requires the password; it is used for that request only and is never
logged or persisted. Without the password, an encrypted backup cannot be
restored. **Restore** on a locked backup asks for its password first; **Unlock
and preview** opens the archive, and the preview follows. **Details** asks the
same way, with **Unlock**.

## Getting a backup off this machine

Backups are written to the backup directory on the machine EMS runs on. If that
disk or SD card fails, they fail with it — and re-flashing after a failed OS
upgrade is exactly the situation a backup is for.

**Download** on any listed backup hands you the archive byte for byte. Keep the
ones that matter somewhere else.

**Bring a backup back** takes one of those files and puts it into the backup
directory, where the normal flow picks it up: inspect it, preview a restore,
restore it. Import only adds the file; it never restores anything by itself.

An import is refused unless it is what it claims to be. The file must carry the
name a backup was created under (`ems-<type>-<purpose>-<timestamp>.tar.gz`,
optionally `.enc`), and an unencrypted archive must contain a manifest of that
type — restore routing reads the type from the name, so a renamed archive would
be restored the wrong way. An import never overwrites an existing backup: a name
that is already there is stored beside it.

Encrypted archives can be imported as they are; unlocking them still needs the
password, exactly as for one created here.

## Delete

Deletion always requires explicit confirmation and can only remove backups
resolved through a server-side safe lookup inside the backup directory —
traversal, absolute paths, symlinks and unknown files are rejected. Deleting a
backup set asks whether to remove only the grouping metadata or the metadata
and its member archives.

To delete many backups at once, tick the box in front of each one, or use the
bar above the list: **Select all**, or one of the kinds (**Complete system**,
**Settings**, **Local databases**, **Analytics data**), which ticks every
backup of that kind; **Clear selection** unticks them. Neither ticks an
archive a full backup holds, so choosing all settings backups never takes a
full backup apart; tick such an archive by hand and the question says that
its full backup will then be incomplete. **Delete selected (N)**
then asks once, naming how many of each kind go, and deletes them all; a full
backup goes with its archive files. While a restore or an InfluxDB upgrade
runs, nothing is deleted this way. A backup that could not be deleted is named
in the message afterwards, and the others are still deleted.

## Old backups are removed by themselves

So that backups do not fill the disk, **Cleanup** among the **System features**
under **Settings & devices → Features** keeps a number of each kind and removes
older ones after each new backup and before each update:

| Kind | Kept by default | Counted |
| --- | --- | --- |
| Everything (system set) | 5 | every one, also those you made by hand |
| Settings only | 10 | automatic ones: before an update, before a restore, when the settings file is brought up to date |
| Local databases | 5 | automatic ones: before a restore |
| Analytics data | 3 | automatic ones: before an InfluxDB upgrade, before a restore |

A backup you made by hand of settings, databases or analytics data stays until
you delete it. An update names its backup `auto`. One an older EMS made is
named `manual`; it counts as automatic all the same when the Admin console
noted it as an update's own, as it has since v0.11.8. An update's backup from
before v0.11.8 counts as made by hand. The backup an InfluxDB way back restores always stays, and so does
the newest of each kind. 0 keeps every backup of its kind. See
[Cleanup](../technical/configuration.md#cleanup).

## No hidden EMS image downgrade

Restore only restores data/config files after compatibility checks. It never
installs or switches to an older EMS image and never changes `docker-compose.yml`
or containers. A backup's recorded source version/commit is informational only.
After a restore, EMS may need a restart/recreate to use the restored files; the
UI says so rather than restarting anything silently.

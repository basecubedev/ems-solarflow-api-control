# Backup and Restore Guide

This is the practical, step-by-step guide for backing up and restoring your EMS
setup. For the full command reference (every flag and the exact archive format)
see [Backup / Restore](../cli.md#backup--restore).

All commands run from the project directory. Backups are written to
`data/backups/` by default. Docker users see the same folder on the host because
`data/` is mounted into the container, so no separate backup volume is needed.
Native Python users use the same project-relative folder.
Docker commands are shown first for common workflows. For detailed restore
examples later in this page, Docker users can run the same `emsctl.py` command
inside the service, for example:

```bash
docker compose exec ems python3 emsctl.py backup restore data/backups/<file>.tar.gz --dry-run
```

## When should I create a backup?

Create a backup:

- **Before an update** (pulling new code, migrating config).
- **Before changing `config.json`** in a big way.
- **Before moving the setup** to another device.
- Now and then, so you have recent local history to restore.

## Quick start: backup before an update

Run these before an update to capture config, local history and (if you use
bundled InfluxDB) analytics history:

Docker:

```bash
docker compose exec ems python3 emsctl.py backup create --type config --password
docker compose exec ems python3 emsctl.py backup create --type databases --password
docker compose exec ems python3 emsctl.py backup create --type influxdb --password
```

Native Python:

```bash
python3 emsctl.py backup create --type config --password
python3 emsctl.py backup create --type databases --password
python3 emsctl.py backup create --type influxdb --password
```

`--password` encrypts each backup. You will be asked for a password (entered
twice). **Keep the password safe — without it the encrypted backup cannot be
restored.**

If you do not want password protection, drop `--password`:

Docker:

```bash
docker compose exec ems python3 emsctl.py backup create --type config
docker compose exec ems python3 emsctl.py backup create --type databases
docker compose exec ems python3 emsctl.py backup create --type influxdb
```

Native Python:

```bash
python3 emsctl.py backup create --type config
python3 emsctl.py backup create --type databases
python3 emsctl.py backup create --type influxdb
```

You can also create `config`, `databases`, and bundled `influxdb` backups on the
dashboard's **Maintenance** page (signed in) without a terminal, see
[Diagnostics and maintenance](../user/dashboard/diagnostics.md#maintenance). The
dashboard creates **unencrypted** archives in the same backup directory; for
password-protected backups use the CLI. The same page can also **restore**
config, database and bundled InfluxDB backups through a guided select →
**Preview restore** → **Confirm restore** flow that wraps this same restore core
(it always creates a rollback backup first). The Admin Console's **Backups**
page creates and restores the same archives and creates no encrypted one either,
see [Backup and restore](../user/admin/backup-restore.md).
`emsctl.py backup restore <archive>` remains the canonical restore command, and
EMS version downgrade / image switching is only handled offline via the CLI,
not the live dashboard.

What to keep in mind when deciding:

- **config** backups may contain credentials or tokens (the dashboard auth
  file, TLS key, the bundled InfluxDB secret, and the credential store with
  every MQTT password together with the key that decrypts it). Encrypt these
  if you store them anywhere shared.
- **databases** and **influxdb** backups hold local energy/runtime history. This
  is not a secret like a password, but it can reveal usage patterns, so it can
  be privacy-relevant.
- You decide whether password protection is needed for your situation.

If you only run the bundled InfluxDB, the `influxdb` backup is the one that
preserves your analytics history. If you do not use bundled InfluxDB, you can
skip it.

`emsctl.py config upgrade` uses the same config backup workflow before writing
normal upgrade changes. In interactive runs, accepting the optional explanatory
comment refresh also uses this config backup workflow when no upgrade backup
has already been created.

## Which backup type do I need?

| Backup type | What it contains | Typical use |
|---|---|---|
| `config` | configuration and related local config files | before updates or config migrations |
| `databases` | local SQLite dashboard/history databases | preserve local dashboard/history data |
| `influxdb` | bundled InfluxDB analytics data | preserve analytics history when using bundled InfluxDB |

Notes:

- A config backup made before v0.11.0 keeps the control tuning and the
  full-charge assist's plan in `config.json`; restored, its runtime state takes
  them from there, so the EMS runs the backup's values at once.
- A **config** backup includes `config.json`, the runtime state, the dashboard
  auth/cert/key files, the bundled InfluxDB secret (only when bundled
  InfluxDB is kept, see below), the built-in MQTT broker's and the MQTT mapping's
  settings (`config/mqtt/`), Find devices' broker list
  (`config/discovery-connections.json`) and the credential store
  (`config/secrets/`: its key and every saved MQTT password and token).
- A **databases** backup includes the local SQLite files
  (`data/ems_dashboard.sqlite`, `data/ems_state.sqlite`). It does **not**
  include InfluxDB data.
- An **influxdb** backup covers **bundled** InfluxDB only. **External InfluxDB
  instances are not backed up by this tool** — they stay user-managed, so use
  your provider's own backup tool for those.
- Bundled InfluxDB is **kept** while it is enabled, and also while it is
  switched off but `data/influxdb` still holds its data: analytics may be off
  only for a while. Its secret then stays in the config backups, and its data
  goes into an InfluxDB backup while the bundled InfluxDB still runs (the Admin
  asks Docker, the EMS and `emsctl` its `/health`). Nothing starts it for the
  backup: a stopped one is reported with the reason `stopped` and a note that
  its data is not in this backup, and the rest of the backup is written as
  usual. Restoring InfluxDB data needs analytics switched on again first.
- A config without `influxdb.enabled` counts as **on**, the way the EMS reads
  it, for the backup as for every other part.

## Where are backups stored?

Default location:

```text
data/backups/ems-config-manual-2026-06-20-120000.tar.gz
data/backups/ems-databases-manual-2026-06-20-120000.tar.gz.enc   # password-protected
data/backups/ems-influxdb-rollback-2026-06-20-122000.tar.gz      # auto rollback
```

Inside the container, the same files are under `/app/data/backups/`.

Older releases may have used `backup/`; those archives are not moved or deleted
and can still be restored by passing the archive path:

```text
./backup/ems-config-manual-2026-06-20-120000.tar.gz
./backup/ems-databases-manual-2026-06-20-120000.tar.gz.enc   # password-protected
./backup/ems-influxdb-rollback-2026-06-20-122000.tar.gz      # auto rollback
```

- `.tar.gz` is a normal (unencrypted) backup.
- `.tar.gz.enc` is a password-protected backup.
- `rollback` in the name marks a safety backup made automatically just before a
  restore.

A new backup never silently overwrites an existing one.

A database backup first takes a consistent snapshot of each SQLite file into a
hidden `.ems-db-backup-…` folder beside that file (in `data/` by default) and
removes it when the backup ends, so `data/` needs room for the databases once
more while it runs. Neither the system temp folder, which in the Admin
Console's container is a small RAM disk that a grown dashboard database does
not fit, nor the backup folder, which the appliance hands to its backup
account, is used for this. The archive itself is written in a hidden
`.ems-backup-part-…` folder in the backup folder and moved out of it whole,
and an archive taken back through the Admin Console arrives in a
`.ems-backup-import-…` folder there. The plaintext of a password-protected
archive lives in a `.ems-backup-decrypted-…` folder in the installation's
data folder (`data/`; the Admin Console finds it through `EMS_INSTALL_DIR`):
written there before it is encrypted into the archive, and decrypted there
for as long as the archive is inspected, verified, imported or restored, so
`data/` needs room for one plaintext copy. Never in the backup folder, which the appliance
exports to its backup account, and never beside the archive, which may sit
on the stick or share the password protects; only a data folder that is
missing or takes no files sends it to the system temp folder. A restore writes each file it puts back
in a hidden `.ems-restore-part-…` folder beside that file and moves it into
place from there, so the move stays atomic; a live database is copied in from
there through SQLite instead.

Each of these folders holds a claim file that its process keeps locked until
the folder is removed, and the claim is removed after everything else in it.
A backup, upload, decryption or restore whose process is killed half-way
leaves its folder behind, plaintext database copies and decrypted archives
included; the next backup or upload then removes every such folder whose lock
is free and that belongs to the account it runs as, beside the databases it
snapshots and in the backup folder, the next decryption or database backup
the decrypted copies in the data folder, and the next restore those beside
each file it writes (a file it skips as unchanged is
not written, so the folder beside it waits for a later restore, or for the next
database backup when it sits beside a database). A process removes its own
folder by the files it put there; anything else in it keeps the folder for
that sweep, and a folder that was not empty when it was made, or that shows
another owner than the claim the process then made in it, such as a directory
someone moved in under its name, is refused untouched. Nothing is removed
recursively: a folder holding a directory stays. A process killed while it
makes its folder, before anything is written into it, or in the last step of
removing it can leave an empty folder, or one holding only an unfinished
claim, which stays. A folder whose backup or restore still runs keeps its lock
and stays, and so does anything it cannot prove a killed one's: a folder
without a valid claim, one another account owns or whose claim it wrote, and
the loose `tmp….part`, `tmp….tar.gz`
and `.import-….part` files that releases before these folders left in the
backup folder, and the loose `.restore-…` files they left beside a restored
file. Those are safe to delete by hand once no backup or restore is running.
On a filesystem without file locks, which some network shares are, the
folders carry no claim: backups and restores work there as before, and a
killed one's folder is not swept.

## Should I use password protection?

Use `--password` when:

- the backup may leave the device (cloud storage, USB stick, another machine),
  **or**
- it is a **config** backup (it can contain credentials/tokens), **or**
- you want to protect local usage history from others.

You can skip it for quick local backups you keep only on the same trusted
machine. The choice is yours — just remember an encrypted backup needs its
password to restore.

## How to list existing backups

List the backup folder:

```bash
ls -lh data/backups/
```

Or open the interactive menu, which also lists available backups when you choose
to restore or inspect:

Docker:

```bash
docker compose exec ems python3 emsctl.py backup
```

Native Python:

```bash
python3 emsctl.py backup
```

## How to inspect a backup

Print a backup's manifest (type, timestamp, included files, checksums):

Docker:

```bash
docker compose exec ems python3 emsctl.py backup inspect data/backups/<file>.tar.gz
docker compose exec ems python3 emsctl.py backup inspect data/backups/<file>.tar.gz.enc
```

Native Python:

```bash
python3 emsctl.py backup inspect data/backups/ems-config-manual-2026-06-20-120000.tar.gz
```

For an encrypted backup, the CLI detects the `.enc` file and asks for the
password automatically. A wrong password aborts cleanly:

```bash
python3 emsctl.py backup inspect data/backups/ems-config-manual-2026-06-20-120000.tar.gz.enc
```

You can also pass `--password` to force password mode explicitly:

```bash
python3 emsctl.py backup inspect data/backups/ems-config-manual-2026-06-20-120000.tar.gz.enc --password
```

To compare a single config file in the backup against your current file:

```bash
python3 emsctl.py backup diff data/backups/ems-config-manual-2026-06-20-120000.tar.gz --file config.json
```

## How to verify a backup

There is no separate "verify" command — verification is built into inspect and
dry-run restore:

1. `backup inspect` reads the manifest and (for encrypted backups) confirms the
   password works.
2. `backup restore --dry-run` validates the archive structure and checks every
   file's checksum **without writing anything**:

```bash
python3 emsctl.py backup restore data/backups/ems-config-manual-2026-06-20-120000.tar.gz --dry-run
```

If the archive is corrupted, has a wrong password, or contains unsafe entries,
these checks fail before any file would be touched.

## How to test a restore with dry-run

Always test first with `--dry-run`. It shows the plan and **never** changes local
files, creates rollback archives, or asks conflict questions:

Docker:

```bash
docker compose exec ems python3 emsctl.py backup restore data/backups/<file>.tar.gz.enc --dry-run
docker compose exec ems python3 emsctl.py backup restore data/backups/<file>.tar.gz --dry-run
```

Native Python:

```bash
python3 emsctl.py backup restore data/backups/ems-config-manual-2026-06-20-120000.tar.gz --dry-run
```

Each file is reported as `would_restore_new`, `would_replace_conflict`,
`would_skip_identical` (or `would_restore_influxdb` for an InfluxDB backup).
When the plan looks right, run the same command without `--dry-run`.

## Restore config

Docker, encrypted:

```bash
docker compose exec ems python3 emsctl.py backup inspect data/backups/<file>.tar.gz.enc
docker compose exec ems python3 emsctl.py backup restore data/backups/<file>.tar.gz.enc --dry-run
docker compose exec ems python3 emsctl.py backup restore data/backups/<file>.tar.gz.enc --on-conflict replace --rollback
```

Docker, unencrypted:

```bash
docker compose exec ems python3 emsctl.py backup inspect data/backups/<file>.tar.gz
docker compose exec ems python3 emsctl.py backup restore data/backups/<file>.tar.gz --dry-run
docker compose exec ems python3 emsctl.py backup restore data/backups/<file>.tar.gz --on-conflict replace --rollback
```

Native Python:

```bash
# 1. Preview (no changes)
python3 emsctl.py backup restore data/backups/ems-config-manual-2026-06-20-120000.tar.gz --dry-run

# 2. Restore for real
python3 emsctl.py backup restore data/backups/ems-config-manual-2026-06-20-120000.tar.gz
```

For an encrypted config backup, just point at the `.enc` file — the CLI asks for
the password automatically:

```bash
python3 emsctl.py backup restore data/backups/ems-config-manual-2026-06-20-120000.tar.gz.enc
```

Because this is an encrypted backup, the CLI will ask for the password. You can
also pass `--password` if you want to force password mode explicitly. Either
way, an encrypted backup cannot be restored without the correct password.

## Restore local SQLite dashboard/history data

```bash
python3 emsctl.py backup restore data/backups/ems-databases-manual-2026-06-20-120000.tar.gz --dry-run
python3 emsctl.py backup restore data/backups/ems-databases-manual-2026-06-20-120000.tar.gz
```

A database backup stores a re-serialized SQLite snapshot, so restoring over an
existing database is normally reported as a conflict even when the data matches.
Existing database files are never overwritten without your confirmation.

## Restore bundled InfluxDB analytics history

InfluxDB restore uses a **replace-style** restore (`influx restore --full`)
inside the bundled container. It replaces **all** bundled InfluxDB data (every
bucket plus org/users/tokens). Test first, then restore:

```bash
python3 emsctl.py backup restore data/backups/ems-influxdb-manual-2026-06-20-120000.tar.gz --dry-run
python3 emsctl.py backup restore data/backups/ems-influxdb-manual-2026-06-20-120000.tar.gz
```

For an encrypted InfluxDB backup, the CLI prompts for the password
automatically (you can still pass `--password` to force it). Only **bundled**
mode can be restored — external InfluxDB is rejected with a clear message.

## Restore a complete local setup

When moving or recovering a full setup, restore in this order so the bundled
InfluxDB token and config stay in sync:

```text
1. Restore config
2. Check config and secret files
3. Restore local SQLite databases
4. Restore bundled InfluxDB analytics data
5. Run status/diagnostic checks
```

Why this order: the config backup brings back `config.json` and the bundled
InfluxDB secret. Because the InfluxDB restore replaces org/users/tokens as well
as history, restoring config first keeps the token and config agreeing.

Example (preview each step first):

```bash
# 1. Config
python3 emsctl.py backup restore data/backups/ems-config-manual-2026-06-20-120000.tar.gz --dry-run
python3 emsctl.py backup restore data/backups/ems-config-manual-2026-06-20-120000.tar.gz

# 2. Check the bundled InfluxDB secret/config are present
#    (deploy/docker/influxdb.env exists; config.json has influxdb enabled, mode bundled)

# 3. SQLite databases
python3 emsctl.py backup restore data/backups/ems-databases-manual-2026-06-20-120000.tar.gz --dry-run
python3 emsctl.py backup restore data/backups/ems-databases-manual-2026-06-20-120000.tar.gz

# 4. Bundled InfluxDB
python3 emsctl.py backup restore data/backups/ems-influxdb-manual-2026-06-20-120000.tar.gz --dry-run
python3 emsctl.py backup restore data/backups/ems-influxdb-manual-2026-06-20-120000.tar.gz

# 5. Checks (next section)
```

The SQLite database restore is independent of InfluxDB, so you can run it at any
point in the sequence.

## What do the restore questions mean?

An interactive restore asks a few questions. In plain language:

- **Create rollback backup before restore? `[y/n/a]`** — make a safety backup of
  your current files first, so you can undo the restore. `y` = yes, `n` = no,
  `a` = abort. Choosing `y` is recommended.
- **Protect rollback backup with password? `[y/n/a]`** — encrypt that safety
  backup. Its password is independent of the source backup's password.
- **Keep / replace / diff / abort (per conflicting file)** — for each existing
  file that differs from the backup: `keep` your current file, `replace` it with
  the backup version, show a `diff`, or `abort` the whole restore. Identical
  files are skipped automatically.
- **InfluxDB replace warning** — confirms that restoring InfluxDB replaces all
  bundled analytics data. Choose `r` to replace or `a` to abort.

If two rollback passwords do not match, or rollback creation fails, the restore
aborts and no partial files are written.

The credential store is decided as a whole by its key, `config/secrets/.secret-key`.
A saved password decrypts with the key it was saved under and no other, so
when the backup's key differs from the one in place -- a backup from another
installation, or a fresh one after a re-flash -- the question is asked once,
for the key, and its records follow: **replace** brings the backup's key and
every password saved under it, **keep** keeps the key in place and leaves out
the backup's records it could not read (`skipped_other_key`). After a
replace, a password this installation saved under its own key and the backup
does not carry can no longer be read; enter it again. With the same key on
both sides each record is an ordinary file.

A replaced file keeps the permissions it had, and its owner when the restore
runs as root, where the filesystem allows it (a refusal is logged and does not
stop the restore); a file the restore creates is readable by its owner only.

A file your config keeps outside the project directory — a certificate or auth
file or database at an absolute path elsewhere — is archived under
`_outside_project/<short hash of its path>/` with its original path in the
manifest. A restore never writes it, neither into the project nor outside it:
emsctl, the dashboard and the Admin Console list it as `skipped_outside_project`
with that path, so you can copy it back from the archive by hand. An archive
whose entry names do not match the origins its manifest records is refused.
An archive made before this, or from a time the file lived at the project
root, keeps the bare file name, and a restore reads that entry as the project
directory's copy under the normal conflict rules; the dashboard says so and
names where the configured file lives.

## What should I check after restore?

```bash
python3 emsctl.py status
python3 emsctl.py diagnose --deep
python3 emsctl.py influx status
```

`influx status` is only relevant when you use bundled/local InfluxDB analytics.
After a config or database restore the CLI names the archive it restored, says
to restart EMS so it reads the restored files, and reminds you to run
`diagnose --deep`.

The built-in MQTT broker runs from files the Admin Console renders out of the
restored settings and passwords. A config restore in the Admin Console does
that as its last step, **Apply the built-in MQTT broker's restored settings**:
a broker that is switched on is started, or re-reads its passwords and access
rules if it is running. After a restore with `emsctl` or from the dashboard
this happens when the Admin Console next starts. A device that connected
before keeps its password.

## Common problems

- **Backup is encrypted and the password is missing or wrong.** An encrypted
  `.tar.gz.enc` backup cannot be restored or inspected without the correct
  password. A wrong password aborts cleanly without changing files. Store the
  password somewhere safe when you create the backup.
- **Dry-run reports conflicts.** That is expected when local files differ from
  the backup. Review the plan, then run the real restore and choose keep/replace
  per file. Database backups almost always show as conflicts (the snapshot is
  re-serialized) even when the data is the same.
- **Bundled InfluxDB is not running.** The InfluxDB backup/restore needs the
  bundled container. Start it (e.g. `python3 emsctl.py influx init`) and check
  `python3 emsctl.py influx status`.
- **External InfluxDB is configured.** This tool does not back up or restore
  external InfluxDB. Use your provider's backup tool; the `influxdb` backup type
  is rejected for external mode.
- **No local SQLite history exists yet.** A fresh install may have no database
  files. A database backup simply records them as not included — it does not
  fail.
- **Restore was aborted before changing files.** Aborting (or any validation
  failure) leaves your files untouched. Fix the cause and try again.
- **Unsure whether to keep or replace a conflicting file.** Use `diff` to see
  the difference, or run `backup diff` beforehand. When in doubt, keep your
  current file and re-check later — you can always restore again.

## What is not backed up?

- **External InfluxDB** data — not handled by this tool; stays user-managed.
- Anything outside the configured config/database/InfluxDB paths.
- A config backup does not include SQLite or InfluxDB data; a database backup
  does not include InfluxDB data. Use the matching backup type for each.

Do **not** copy `data/influxdb` by hand while InfluxDB is running — use
`backup create --type influxdb`, which takes a consistent snapshot via the
official `influx backup` CLI.

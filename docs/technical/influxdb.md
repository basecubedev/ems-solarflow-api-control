# InfluxDB Analytics Backend (optional)

The EMS dashboard can store telemetry history in InfluxDB 2.x to power its
**Analytics** page with long-range, downsampled charts. This is an **optional**
feature.

> InfluxDB is not required for normal EMS operation. The controller writes power
> targets to hardware regardless, and the dashboard keeps a built-in SQLite
> history when InfluxDB is disabled. `influxdb.enabled` defaults to `true` for
> new configs so long-term analytics support is available out of the box; set it
> to `false` in `config.json` to opt out. A config without the key counts as on
> everywhere: the EMS, the Admin's container plan and status, the dashboard and
> the backups read it the same way. Without a config.json the Admin and the
> dashboard configure no analytics; every `emsctl` command treats a missing file
> as an empty config, so its explicit `influx init` and
> `backup create --type influxdb` still count analytics as on. The Admin sets
> the bundled InfluxDB up only while `influxdb.secret_file` is
> `config/influxdb.env`, the file the Docker containers read; with any other
> path, the release default included, it shows "Configured · not set up", since
> the setup would write the secret into a container that is thrown away.
> Enabling the flag does not start
> anything by itself — bundled InfluxDB still needs the normal Docker/Admin/`emsctl`
> setup flow (secrets, schema, container startup), and the EMS control loop never
> starts Docker on its own.

Config is the source of truth: the `influxdb` block in `config.json` defines the
org, bucket prefix, retention and downsampling tasks, and `emsctl.py influx
sync` reconciles the live InfluxDB instance to match it.

## Deployment assets

Official, supported deployment assets live under `deploy/`:

| Path | Purpose |
|---|---|
| [`deploy/docker/compose.influxdb.yml`](../../deploy/docker/compose.influxdb.yml) | Docker Compose service for the bundled InfluxDB 2.x; the one pin of its image |
| [`deploy/docker/compose.ems-influx-env.yml`](../../deploy/docker/compose.ems-influx-env.yml) | Overlay giving the EMS container the shared `INFLUXDB_TOKEN` |
| [`deploy/docker/influxdb.env.example`](../../deploy/docker/influxdb.env.example) | Reference template; the env file is normally generated for you |

`deploy/docker/influxdb.env` itself is **gitignored** and holds local secrets.
The zero-config flow generates it for you with secure random values; never
commit it.

For the standalone developer telemetry-capture and state-transition analysis
workflow (separate org/buckets, read-only capture scripts), see
[develop/influxdb/](../../develop/influxdb/),
[docs/develop-tool-influxdb-telemetry.md](../developer/design-notes/develop-tool-influxdb-telemetry.md)
and
[docs/develop-tool-influxdb-state-transition-analysis.md](../developer/design-notes/develop-tool-influxdb-state-transition-analysis.md).
That setup is development-only and independent of this production path.

## Analytics in a Docker installation (no repo checkout, recommended for endusers)

Analytics is switched on in the Admin Console: **Analytics enabled** under
**Features**, in step 03 Settings of the guided setup or later on the
**Features** tab of
[Settings & devices](../user/admin/maintenance.md#3--change-settings). You
never touch the `deploy/` assets above. Chosen in the guided
setup, it is prepared with the EMS: the console runs
`install-docker.sh --no-start --analytics`, which generates
`config/influxdb.env` (local secrets, gitignored, never printed) and sets up
the `with-analytics` Compose profile. Switched on later, **Restart EMS now** on
**Services** starts the bundled InfluxDB and creates its buckets; see
[Maintenance](../user/admin/maintenance.md#2--restart-ems-or-repair-analytics).

Docker Bootstrap's `sh install-docker.sh --analytics` is discontinued since
v0.11.0, like Docker Bootstrap itself; see
[Docker Bootstrap (discontinued)](../user/docker-bootstrap.md).

In a Docker installation the secrets live in `config/influxdb.env` (next to
`config.json`, both under the mounted `config/` folder), so `config init
--analytics` sets:

```json
"influxdb": {
  "enabled": true,
  "mode": "bundled",
  "auto_init": true,
  "auto_sync": true,
  "secret_file": "config/influxdb.env"
}
```

Bundled InfluxDB is the technical backend; the enduser-facing feature is just
**Analytics**. The single `docker-compose.yml` means there is no overlay `-f`
chain to remember.

> **`emsctl influx init` and `deploy/docker/*` are the repo/native poweruser path.** They
> remain supported for repository checkouts and use the default
> `secret_file: deploy/docker/influxdb.env`. Existing configs that still point
> at `deploy/docker/influxdb.env` keep working unchanged. The Docker
> installation above does not require cloning the repository. `emsctl stack up`,
> which started the EMS container and InfluxDB from a checkout without the Admin
> Console, was removed in v0.11.0.

## Native / repo power-user bundled path

> New users should not start here. The default beginner path is the Docker
> installation above, which uses `config/influxdb.env`. This section is the
> repo/native poweruser path: it runs `emsctl` on the host and uses the default
> `deploy/docker/influxdb.env` secret file.

This bundled path is for repository checkouts running `emsctl` natively. You do
**not** need to understand InfluxDB tokens, create env files, or pick passwords.

1. In `config.json`, enable InfluxDB (the defaults already select bundled mode):

   ```json
   "influxdb": {
     "enabled": true,
     "mode": "bundled",
     "auto_init": true,
     "auto_sync": true,
     "secret_file": "deploy/docker/influxdb.env",
     "url": "http://influxdb:8086",
     "host_url": "http://127.0.0.1:8086",
     "org": "ems",
     "token": "",
     "token_env": "INFLUXDB_TOKEN",
     "bucket_prefix": "ems"
   }
   ```

2. Run the complete, one-command setup for Analytics history:

   ```bash
   python3 emsctl.py influx init
   ```

   This is the full end-to-end bootstrap. It generates
   `deploy/docker/influxdb.env` with secure random secrets (if missing), starts
   the bundled InfluxDB container, waits until it is reachable, and (when
   `auto_sync` is true) reconciles buckets/retention/downsampling tasks from
   `config.json`. After it prints success, the dashboard's Analytics page can
   connect — **no manual Docker Compose, `.env`, bucket, retention or task setup
   is required.**

Useful `influx init` variants:

```bash
python3 emsctl.py influx init              # full setup: secrets, start, sync
python3 emsctl.py influx init --no-start   # only create/merge the secret file
python3 emsctl.py influx init --no-sync    # start, but skip the schema sync
python3 emsctl.py influx status
```

`influx init` is **idempotent and safe to rerun**: it never overwrites an
existing token or password, only fills in missing values, and prints a redacted
summary (never raw secrets). The generated file uses `0600` permissions where
the filesystem supports it.

### What `enabled`, `auto_init` and `auto_sync` mean

- **`enabled: true`** turns on InfluxDB/Analytics usage and is the default for
  new configs. It only enables support; the bundled backend still relies on the
  Docker/Admin/`emsctl` setup/init flow for secrets, schema and container
  startup. While disabled, `influx init` exits with a clear message and does
  nothing else.
- **`auto_init: true`** lets the Admin console bootstrap the bundled InfluxDB
  backend when it applies Analytics: it prepares the secrets and starts InfluxDB
  before the EMS restarts. `emsctl influx init` is a command of its own and does
  the same whenever it is run. It does **not** mean the EMS controller starts
  Docker containers during the normal control loop — it never does.
- **`auto_sync: true`** tells the setup commands to apply the bucket, retention
  and task schema automatically once InfluxDB is reachable, and lets the
  running EMS keep it in place (see
  [The EMS keeps the schema in place](#the-ems-keeps-the-schema-in-place)).
  With `auto_sync: false`, nothing creates the schema by itself: `influx init`
  still prepares and starts bundled InfluxDB, then prints the next step to run
  manually:

  ```bash
  python3 emsctl.py influx sync
  ```

> Leave `influxdb.token` empty: bundled mode reads the token from the generated
> secret file (the variable named by `token_env`, default `INFLUXDB_TOKEN`), so
> no secrets live in `config.json`. The `DOCKER_INFLUXDB_INIT_*` bootstrap
> values are applied **only** on an empty data directory (`data/influxdb`);
> changing them later does not re-initialize InfluxDB.

> **`url` vs `host_url`:** in bundled mode InfluxDB runs in Docker, where its
> Docker service name (`url`, `http://influxdb:8086`) is only resolvable from
> inside the Docker network. So in bundled mode anything running **on the host**
> connects via `host_url` (default `http://127.0.0.1:8086`, the published
> loopback port) — that includes both the host-side `emsctl` commands
> (`influx init`/`sync`/`status`) **and the natively-running EMS:
> its telemetry writer and the dashboard analytics provider**. Only an EMS
> running *inside* a container uses `url` (the service name); the compose overlay
> sets `EMS_IN_CONTAINER=1` to force that. Legacy configs without `host_url` fall
> back to the loopback default automatically. External mode always uses `url`,
> for both runtime and CLI.
>
> The roles are:
>
> - `url` — runtime URL for EMS running **inside** Docker/a container.
> - `host_url` — host/native URL for `emsctl` and a natively-running EMS in
>   bundled mode (default `http://127.0.0.1:8086`).
> - `secret_file` — local bundled secret file generated by `emsctl influx init`;
>   the natively-running EMS reads `INFLUXDB_TOKEN` from it automatically.
>
> **Native EMS + bundled Docker InfluxDB is a supported setup.** After
> `python3 emsctl.py influx init` neither the runtime nor `emsctl` needs a manual
> `export INFLUXDB_TOKEN=...`: the token is resolved from the secret file.

> **Custom `secret_file` and the bundled InfluxDB:** the bundled Compose overlays
> read a fixed `env_file` (`deploy/docker/influxdb.env`). If you point
> `secret_file` at a different path, `influx init` refuses to
> start the bundled container (so generated secrets can never silently diverge
> from what Compose reads). `influx init --no-start` still writes the custom
> file. Keep `secret_file` at the default to use the one-command bundled flow.

The `--json` flag on `influx init`, `influx sync` and `influx status` prints exactly one machine-readable JSON object on stdout (Docker
command traces go to stderr), and never includes raw token values.

The native writer enqueues one raw sample **every EMS control loop**, so the raw
bucket keeps the highest available sampling resolution. This is independent of
`dashboard.write_interval_seconds` (which only governs the SQLite dashboard
history). To throttle raw writes, set `influxdb.raw_write_interval_seconds` to a
positive number of seconds; `0` (the default) or `null` writes every loop.

## Local data directory and backups

Bundled InfluxDB stores its database state in a repo-local bind-mounted
directory:

```text
data/influxdb/
```

This keeps all local EMS runtime/history data together under `./data/`:

```text
data/
  ems_dashboard.sqlite
  ems_state.sqlite
  runtime-state.json
  influxdb/            # bundled InfluxDB internal data
```

`data/influxdb` is **gitignored** (the whole `data/` tree is) — never commit it.
`emsctl.py influx init` creates the directory (idempotent)
before starting the container, and report it:

```text
InfluxDB data directory: data/influxdb
```

### Recommended: managed backups via `emsctl backup`

For a step-by-step walkthrough, see the
[Backup and Restore Guide](backup-restore.md).

Use the built-in backup tool rather than copying files by hand. It produces
self-describing, optionally encrypted archives and never copies a live database:

```bash
python3 emsctl.py backup create --type config      # config.json, runtime state, secrets
python3 emsctl.py backup create --type databases   # local SQLite (consistent snapshots)
python3 emsctl.py backup create --type influxdb    # bundled InfluxDB data (official backup)
```

- **Config backup** — `config.json`, runtime state, dashboard auth/cert/key,
  the bundled InfluxDB secret file and the credential store. May contain secrets.
- **Database backup** — `data/ems_dashboard.sqlite` and `data/ems_state.sqlite`,
  snapshotted with the SQLite online backup API. InfluxDB data is **not** part of
  this archive.
- **InfluxDB backup** — bundled InfluxDB data via the official `influx backup`
  CLI, packaged under `influxdb/` in the archive. Docker users run it inside the
  `ems` container (the CLI ships in the image; no Docker socket needed); native
  users run it from the repo, where it drives the `ems-influxdb` container via
  `docker compose`. The live `data/influxdb` directory is never copied while
  InfluxDB is running. **Bundled mode only** — external InfluxDB is rejected (use
  your provider's backup tool). Restore uses `influx restore --full`
  (replace-style) and offers a rollback InfluxDB backup first. See
  [Backup / Restore](../cli.md#backup--restore) for the full flow, password
  protection and post-restore checks.

### Recommended restore order (migrating / recovering)

`influx restore --full` is replace-style and restores InfluxDB metadata (org,
buckets, users, tokens, dashboards) **and** time-series data, so the bundled
token and config must agree. Restore in this order:

1. **Restore the config backup first** — brings back `config.json` and the
   bundled InfluxDB secret (`deploy/docker/influxdb.env`).
2. **Verify** the bundled InfluxDB secret/config files are present.
3. **Restore the InfluxDB backup** (bundled mode only — external InfluxDB is not
   supported by EMS backup/restore; restore can replace existing analytics
   history, so create a rollback first; encrypted backups require the password).
4. **Verify**:

   ```bash
   python3 emsctl.py influx status
   python3 emsctl.py diagnose --deep
   ```

See [Backup / Restore](../cli.md#backup--restore) for the full flow.

### Manual (offline) archive

When the stack is **stopped**, you can also archive the on-disk state directly
(`config.json`, `data/` and the secret file). Do not copy `data/influxdb` while
InfluxDB is running — use `backup create --type influxdb` instead.

```bash
tar -czf ems-backup.tar.gz config.json data/ deploy/docker/influxdb.env
```

> **Migrating from an earlier RC named volume.** Earlier `v0.6.0`
> release-candidate builds stored bundled InfluxDB data in a Docker **named
> volume** (`influxdb-data`) instead of `./data/influxdb`. New setups use the
> local directory. The old named volume is **not** removed automatically; if you
> need its history, export/import or manually copy the Docker volume into
> `data/influxdb` (with the container stopped) before removing it, e.g.
> `docker volume ls | grep influx` to find it. A fresh `data/influxdb` simply
> starts empty.

## Upgrading the bundled InfluxDB

The bundled InfluxDB image is pinned in one place,
[`deploy/docker/compose.influxdb.yml`](../../deploy/docker/compose.influxdb.yml),
to an exact `2.x.y` tag. The installers, the root `docker-compose.yml`, the
developer stack under `develop/influxdb/` and the licence inventory repeat
that line; `python3 tools/bundled_influxdb.py --check` names a copy that
differs and `--sync` rewrites them, and a test fails while one differs. CI's
analytics job starts the pinned image itself rather than a copy of it.

**New versions are tracked by Dependabot.** Its `docker-compose` block watches
`deploy/docker/` and opens a pull request when Docker Hub carries a newer
`influxdb` tag of the same form; **Repo dependency refresh** then carries the
pin into the copies. The `docker` block only ever read the `Dockerfile`, whose
`influxdb` stage ships the `influx` CLI and not the server, which is how the
server stayed on 2.7 while the CLI stage moved to 2.9. A release on GitHub
reaches Docker Hub a few days later, through the official-images review;
Dependabot sees it from then on.

**What an upgrade does to the data.** InfluxDB 2.x upgrades in place: the new
`influxd` converts the metadata (`influxd.bolt`, `influxd.sqlite`) at its first
start, keeping a copy of the old `influxd.bolt` beside it, and leaves the time
series as they are. The step is one way. From 2.8 on the conversion hashes the
API tokens, and from 2.9 that is the default; an older `influxd` refuses the
converted directory with *DB contains record of unknown migration*, and
`influxd downgrade` below 2.8 erases every token. The EMS never reads a token
back from InfluxDB (it keeps its own in `influxdb.env`), so hashing changes
nothing for it.

A Guided Setup over an existing installation keeps the InfluxDB version its
data was written by in the new `docker-compose.yml`, so the version moves
only on purpose: the version the InfluxDB container ran, or else the one the old
compose file named. When a Setup with Analytics on finds InfluxDB data in
`data/influxdb` and neither names a version, it stops, before it writes
anything, and asks for it rather than start some version on the data. A Setup
that fails after the installer wrote the new compose file still leaves the
dated version named in it, and while the installer runs the dating is noted
beside the Setup's marker, so a retry dates the data the same way even when
the Admin stopped in between. The note counts only while `docker-compose.yml`
names nothing or the version that Setup wrote; a file changed since says
more. `install-docker.sh --no-start --force` and a native `emsctl
influx init` after a `git pull` take the version the release pins, which
upgrades InfluxDB in place without a backup.

**The Admin upgrade** (the **Analytics database** row on the Admin's
**Updates** page, `admin/influx_upgrade.py`)
is the supported way for an installation to move. It is offered only where
its way back would work (the checks below that need no backup) and the device
has the memory for it, runs only on confirmation, and stops before changing
anything when InfluxDB is not running, cannot list its buckets and tasks with
the EMS token, the new image cannot be downloaded, or the backup cannot be
verified:

1. list the buckets and tasks InfluxDB holds, with the EMS token;
2. download the new image;
3. take a full InfluxDB backup (`emsctl backup create --type influxdb`) and
   verify its checksums; it is an ordinary archive under **Backups**;
4. record both versions, the backup and the lists in
   `influxdb-upgrade.json` in the Admin data directory;
5. name the new image in `docker-compose.yml` and recreate the `influxdb`
   service;
6. wait for the new version to answer, and check that the container runs the
   new image, `influxd version` reports it, and every bucket and task is still
   listed.

**Memory.** The first start of the new version loads every shard again; with
the default retention InfluxDB holds about 400 shards after five years, and
how much memory that takes grows with the shards and the series, not with the
size on disk. The plan therefore reads what InfluxDB holds now (anonymous
memory plus swap of `influxd`, PID 1 of its container, from
`/proc/1/status`) and the host's free memory (`MemAvailable` from
`/proc/meminfo`, which a container sees as the host's, plus the free swap from
`/proc/swaps`). A zram device's free swap counts half, because the pages it
takes are compressed into the memory `MemAvailable` already counts; a swap
file counts in full, slow as it is. The upgrade needs 20 % of what InfluxDB
holds plus 64 MB free (`MEMORY_GROWTH_SHARE`, `MEMORY_RESERVE_MB`): in a VM
shaped like a Raspberry Pi 3B+ the new version's first start peaked about
15 % above the process it replaced, and the backup runs beside the old one.
With less, the plan's state is `low_memory`, its `memory` field names the
three figures, the Updates page says how much is needed and free, and an
upgrade started anyway is refused before anything changes. A database grown
far past the defaults is measured, not guessed. Where a figure cannot be read
(no `/proc` access, Docker refusing the exec, PID 1 not `influxd`) the check
gives way. A failed start names its likely cause: Docker reports a container
it stopped for lack of memory where the kernel's memory cgroup is on, and a
start killed with exit code 137 -- what the kernel's own OOM killer leaves on
a Raspberry Pi, whose kernel switches the memory cgroup off -- is named as
killed. A check that broke because InfluxDB restarted says so instead of
reporting the listing it could not finish.

The first start converts the data and loads every shard, at a speed that
depends on the hardware and the history. In the Pi-3B+-shaped VM (903 MB of
RAM, half a laptop core, SD-card speed, zram swap) five years at the default
retention for three devices took about 3 minutes to upgrade and 6 minutes to
roll back; no real board has measured it. So time alone never ends the wait: after 15 minutes
(`SLOW_START_SECONDS`) the running step notes that InfluxDB is still starting,
and the wait goes on until InfluxDB answers, its container is reported not
running six polls in a row or starts again more than twice (a crash loop Docker
keeps restarting), or the operator ends it with **Stop waiting**
(`POST /api/admin/maintenance/influxdb/stop-waiting`, taken only by a wait past
that mark). Stopping ends the run as not completed and leaves InfluxDB as it
is, possibly still converting; the upgrade's record then offers the way back,
and **Check again** (`POST /api/admin/maintenance/influxdb/recheck`, offered
by the plan's `recheck` while the compose file and the container name the new
image and the container runs) records
the upgrade as done once InfluxDB answers on the new version with every bucket
and task it held, without touching a container. Both checks compare the IDs
listed before the upgrade, so a bucket or task the EMS made anew under an old
name does not count. InfluxDB answers when `influx ping --host
http://localhost:8086` reaches it, and each command of a check has two minutes
(`CHECK_TIMEOUT_SECONDS`): right after a start with years of history, the
Pi-shaped VM once took longer than the half minute the Admin otherwise gives a
command in a container. The way back's empty start and its check wait the same
way. Only putting InfluxDB back after a failed way back
cannot be stopped and gives up after 15 minutes, leaving the record that offers
nothing more until the operator has looked. The page asks not to restart the
system meanwhile.

While it runs, analytics pauses and the EMS keeps controlling; its writer
holds up to 600 batches (50 minutes at the default 5 s loop) and writes them
once InfluxDB answers, so a longer conversion loses the readings before the
last 50 minutes. Nothing rolls back by itself.

**The way back** (*Roll back to …*) restores that backup on the previous
version. Before it changes anything it checks that the backup verifies, that
an EMS is there to restore it, that `config/`, `data/` and `data/influxdb` are
plain directories (a symbolic link is refused), that `docker-compose.yml`
mounts `./data/influxdb`, that `config/influxdb.env` holds the setup values
with the EMS token, and that `data/` has room for twice the backup. Then
InfluxDB stops, `data/influxdb` is renamed to
`data/influxdb-<version>-set-aside-<time>` (never deleted), the previous image
starts empty with fresh anonymous volumes and sets itself up from the
`DOCKER_INFLUXDB_INIT_*` values, the backup is restored with
`influx restore --full`, and the same buckets and tasks are checked again.
The image sets itself up on a temporary server on another port, points the
CLI configuration at it and only then starts the server that stays; the
restore therefore waits for an answer at port 8086 itself. Asked through the
CLI configuration, the temporary server answered for the real one in the
slow VM and the restore found nobody listening.
What InfluxDB recorded after the backup stays only in the set-aside directory.
The readings of the minutes the way back takes are lost: the EMS writes what
it held into the empty previous version as soon as it answers, and the
restore replaces it. It is offered while `docker-compose.yml` still names the
upgraded image and the backup is still in the backup directory.

When a step of the way back fails, InfluxDB is put back as it was before it:
what the attempt started is moved to
`data/influxdb-<version>-failed-way-back-<time>`, the set-aside data returns to
`data/influxdb`, `docker-compose.yml` names the upgraded image again, and
InfluxDB starts on it with fresh anonymous volumes; the way back stays on
offer. It counts as put back when it answers again, or, if it did not answer
before the way back either, when data, compose file and container are as
they were. Only when that fails too, or when a failed rename leaves the data
where no check can find it, is the record left as a failed way back, and the
page offers neither direction until the operator has looked and removed
`influxdb-upgrade.json` from the Admin data directory. To put InfluxDB back by
hand after that, stop it, move `data/influxdb` aside if the message says it
holds what the way back started, rename the set-aside directory to
`data/influxdb`, name the upgraded image in `docker-compose.yml` again and
start it with `--force-recreate`. An upgrade the Admin did not finish (it restarted
meanwhile) counts as a failed one: the way back is offered and a later
upgrade may run.

An upgrade or a way back holds the container-action and restore locks, so
**Restart EMS now**, **Repair analytics**, a restore, a Guided Upgrade, an
Admin update, a System Build resume or return and a Guided Setup prepare or
start are refused as busy while it runs. It does not start beside any of them either, nor while an
Admin update is in progress; the job and those writers start under one lock,
so neither can slip in between the other's checks and its start. If the
Admin itself restarts during a way back, the record stays *rolling back*: the
page offers neither direction and names where the record last saw the data.
A recreate with fresh anonymous volumes leaves the previous `/etc/influxdb2`
volume behind unattached (a few kilobytes of CLI settings); `docker volume
prune` removes it.

**By hand**: back up first, then move the image and recreate only InfluxDB. In
the directory of a Docker installation, after setting `image:` of the
`influxdb` service in `docker-compose.yml` to the release's pin:

```bash
docker compose exec ems python3 emsctl.py backup create --type influxdb
docker compose --profile with-analytics up -d influxdb
docker compose exec ems python3 emsctl.py influx status
```

In a native checkout, whose `git pull` already moved the pin:

```bash
python3 emsctl.py backup create --type influxdb
docker compose -f docker-compose.example.yml -f deploy/docker/compose.influxdb.yml \
  -f deploy/docker/compose.ems-influx-env.yml up -d --force-recreate influxdb
python3 emsctl.py influx status
```

The way back by hand: stop InfluxDB, rename `data/influxdb` and create it
empty, put the previous `image:` back, start it
with `docker compose --profile with-analytics up -d --force-recreate
--renew-anon-volumes influxdb` (it sets itself up from `influxdb.env`; without
fresh anonymous volumes it finds the old CLI configuration in `/etc/influxdb2`
and refuses), and restore the backup with
`emsctl backup restore <archive> --on-conflict replace`. The files belong to
InfluxDB's user, so the moves need root, for example
`docker run --rm -v "$PWD/data:/d" --entrypoint sh <influxdb image> -c 'mv …'`.

A native checkout's `emsctl backup` only starts the InfluxDB container that
ran on the data and creates none, so a pulled pin never converts the data
before the backup has read it. After `docker compose down` there is no such
container: name the image that wrote the data in
`deploy/docker/compose.influxdb.yml` (after a pull that moved the pin, the
earlier one), start it with `emsctl influx init` and back up then. A restore may
create a container, since what it restores replaces the data. `emsctl influx init` does recreate InfluxDB on a
changed pin. Only an `influxdb:2.x[.y]` image line is managed; a digest, a
registry prefix or another flavour is left to its owner.

## Advanced / external path

To point the EMS at an InfluxDB you run yourself, use `mode: "external"` and
provide a token. External InfluxDB is **user-managed**: the setup helpers never
create secrets or start/stop containers for it.

```json
"influxdb": {
  "enabled": true,
  "mode": "external",
  "auto_init": false,
  "auto_sync": true,
  "url": "http://192.168.1.50:8086",
  "org": "ems",
  "token": "",
  "token_env": "INFLUXDB_TOKEN"
}
```

```bash
export INFLUXDB_TOKEN=...        # or set influxdb.token directly
python3 emsctl.py influx init    # validate settings, check connectivity, sync
python3 emsctl.py influx status
```

For external mode, `influx init` does **not** touch Docker. It validates the
`url`/`org`/`token`/`bucket_prefix` settings, checks that the server is
reachable, and — when `auto_sync` is true — reconciles the schema. With
`auto_sync: false` it only validates and checks connectivity; run
`python3 emsctl.py influx sync` to apply the schema.

If the EMS runs outside the Docker network, set `url` to the reachable address
(e.g. `http://localhost:8086`).

### Manual bundled setup (without the helpers)

If you prefer to manage the bundled compose files by hand, copy the template,
set strong secrets, and run compose from the repo root with the base compose
file first (so the `env_file` path resolves correctly):

```bash
cp deploy/docker/influxdb.env.example deploy/docker/influxdb.env
# edit deploy/docker/influxdb.env: set INFLUXDB_TOKEN and DOCKER_INFLUXDB_INIT_PASSWORD
docker compose \
  -f docker-compose.example.yml \
  -f deploy/docker/compose.influxdb.yml \
  -f deploy/docker/compose.ems-influx-env.yml up -d
python3 emsctl.py influx sync
```

For a simple single-token setup keep `DOCKER_INFLUXDB_INIT_ADMIN_TOKEN` equal to
`INFLUXDB_TOKEN`.

## Bucket and task sync (`emsctl influx`)

Buckets and downsampling tasks are **not** created by hand — they are
reconciled from `config.json` by `emsctl.py influx`:

```bash
# Reconcile the live InfluxDB to match config.json (idempotent, safe to rerun):
#  - create missing buckets ({bucket_prefix}_raw, _1m, _5m, _1h; _30m and
#    _forecast while the forecast is switched on)
#  - align bucket retention with influxdb.retention.*_days
#  - create/update downsampling tasks for each influxdb.downsampling entry
#  - disable tasks that are no longer configured, and any duplicate of one
#    that is still configured
python3 emsctl.py influx sync

# Create what is missing, bring the EMS's own tasks' Flux up to date and
# delete nothing (what the Admin console's Restart EMS now and Repair
# analytics run; the EMS runs the same, see below):
python3 emsctl.py influx sync --safe

# Report live buckets, tasks and task health:
python3 emsctl.py influx status
python3 emsctl.py influx status --json

# Delete the tasks sync disabled (list them first):
python3 emsctl.py influx prune --dry-run
python3 emsctl.py influx prune
```

`sync` requires `influxdb.enabled = true` and a resolvable token. In bundled
mode the token is read automatically from the generated secret file, so no
manual `export` is needed; in external mode provide it via `influxdb.token` or
the `token_env` variable. Running `sync` twice with unchanged config performs no
writes the second time.

Rerunning a `sync` is always safe; running two **at the same time** is not.
InfluxDB does not make task names unique, so two syncs that both find a task
missing both create it, and the extra keeps writing the same window. Every sync
on the host therefore takes one lock (see
[The EMS keeps the schema in place](#the-ems-keeps-the-schema-in-place)); a
duplicate can still come from an older release or from a sync run on another
machine against the same InfluxDB. A later `sync` switches the duplicate to
`inactive` and reports it as `disabled (duplicate)`; it is not deleted, because
disabling is reversible and deleting is not. `influx prune` is the separate
second step that removes it.

A second `downsampling` entry with the same `target` asks for the same task, so
it is reported as `disabled (duplicate_target)` instead — that one is a
configuration mistake rather than a race, and the fix is to remove the extra
entry.

### The forecast's buckets

Beside the operator's downsampling chain the schema carries two more buckets
once the [forecast](forecast.md) is switched on. The schema keeper and
`emsctl influx sync` create them, and the task below, only while it is on; the
keeper is woken as the forecast starts, so they are there within seconds; with
`influxdb.auto_sync: false` there is no keeper, and switching the forecast on
needs an `emsctl.py influx sync` before it can store anything.
Switching the forecast off again removes nothing: buckets, task and data stay,
and a sync or prune leaves the task as it is.

- `<prefix>_30m` holds half-hour means of everything the 5-minute bucket holds,
  written by its own task `<prefix>-downsample-30m` from `<prefix>_5m`. The
  forecast learns from years of history, longer than the 5-minute bucket keeps.
  A chain without a 5-minute bucket, or one that makes half-hours itself, gets
  no such step. Like every other step, it is recomputed once over the time its
  source still covers, so an installation that already has a year of 5-minute
  data starts with a year of half-hours.
- `<prefix>_forecast` holds the weather, the learned model, the issued
  forecasts and their accuracy, and the past year's unused sun, grid energy
  and the devices' daily efficiency sums, which the forecast reads from the
  five-minute bucket once a night. Only the EMS writes to it, and only while the
  forecast is switched on.

`influxdb.retention.thirty_minute_days` and `influxdb.retention.forecast_days`
set how long they keep their data, ten years (3650 days) by default. Both carry
little: a half-hour point per device and a few weather and forecast series.
They still add a shard every week, and InfluxDB loads every shard when it
starts, so a board with 1 GB of memory is better served by shorter periods.

### Removing what `sync` retired

`sync` never deletes a task, so disabled ones accumulate and every later `sync`
repeats them. `influx prune` clears them, and it removes **only** what `sync`
already stopped:

- a task owned by this `bucket_prefix` that the config no longer names, or a
  duplicate of one it still names, and that is already `inactive` — deleted,
  with the same reason `sync` gave it;
- the same task while it is still `active` — reported as `kept (still_active)`
  and left alone. Stopping a task and removing it stay two decisions, so a
  `prune` on its own can never take a running task out from under the
  dashboard. Run `sync` first;
- anything not owned by this prefix — never touched, whatever its state.

`--dry-run` lists what would go without deleting anything. A task the API
returns without a usable id is skipped, because nothing can be addressed to it.

Admin removes the container of a one-off run it killed, so a retry does not
normally meet the first run still working. When that removal fails — a wedged
Docker daemon can defeat it — the error names the container it left behind, and
that container has to go before the action is tried again.

### The EMS keeps the schema in place

The setup commands run the sync once, and not every installation path reaches
them: a fresh appliance install starts InfluxDB and the EMS together, and
InfluxDB's own first-start setup creates only `<prefix>_raw` (kept forever,
not for `raw_days`). So while `enabled` and `auto_sync` are true, the running
EMS syncs the schema itself:

- about 20 seconds after it starts;
- again after 30 s, 1, 2, 5 and then every 10 minutes for as long as InfluxDB
  does not answer or refuses — it never gives up;
- and every 30 minutes once the schema is in place, so a bucket or task that
  goes missing later comes back. A complete schema costs a few lookups and no
  writes; a bucket whose retention differs costs one more query, once.

It runs the **safe** sync, like `influx sync --safe` and the Admin console's
**Restart EMS now** and **Repair analytics**: it creates the buckets and tasks
that are missing, brings the Flux of the tasks it names up to date, and deletes
nothing. The one thing it does beyond them is to apply a retention you confirmed
in the Admin console, below.

- A retention is shortened only when no point in the bucket is old enough to
  fall out of it. An appliance whose raw bucket has kept months of telemetry
  forever keeps it, because that bucket is then the only history there is — the
  downsampling tasks only aggregate forward from the moment they exist. The EMS
  says so once as `event=influx_schema_retention_kept` and does not ask that
  bucket again while it runs; `influx sync` (without `--safe`) applies the
  configured retention and deletes the older data.
- A retention you change in the Admin console's settings and confirm there is
  applied after all, older data included: confirming the change records each
  bucket, its InfluxDB and its new retention in
  `data/influx-retention-confirmed.json`, as long as `influxdb.auto_sync` is
  on. Once the EMS runs the saved settings on real hardware (not in simulation
  or replay), it applies exactly that retention, logs
  `event=influx_schema_confirmed_retention_applied` and removes the entry.
  An entry counts only for the bucket, InfluxDB and retention it names. An EMS
  running settings that name another retention or InfluxDB leaves it for the
  restart. As the EMS starts, it removes every entry confirmed before it read
  settings that do not ask for it — a backup restored, `config.json` edited by
  hand, analytics or `auto_sync` switched off, another InfluxDB — and logs
  `event=influx_schema_confirmed_retention_dropped`; such a retention keeps the
  rule above, and setting it again later needs a new confirmation. An apply
  that switches analytics or `auto_sync` off or back on clears the earlier
  entries as well; a retention changed in that same apply is still recorded. A retention InfluxDB refuses is logged once as
  `event=influx_schema_confirmed_retention_refused`; the entry stays and the
  rest of the schema is still reconciled. An entry the EMS cannot remove is
  logged once as `event=influx_schema_confirmed_retention_unsettled`.
  `influx status` marks a bucket whose confirmed retention is still to come
  with `"confirmed_retention": true`.
- Every change to a retention in days asks InfluxDB for the shard-group
  duration it would give a new bucket with that retention (1 hour below 2
  days, 1 day below 180 days, 7 days above). A bucket made to keep its data
  forever has week-long shard groups, and InfluxDB refuses a retention shorter
  than them. A retention of 0 is sent as an expiry of 0, which is what makes
  InfluxDB keep a bucket's data forever.
- A check that fails — InfluxDB
  still settling, a query that times out — keeps the retention for that round
  and is asked again in the next one; the first such failure for a bucket is
  logged as `event=influx_schema_retention_unchecked`.
- A task whose Flux differs from the one this EMS writes, as after an update
  that carries a field further, gets the new Flux: the EMS owns the task names
  it gives, and a task's Flux holds no data. What the task aggregates from then
  on reaches the downsampled buckets; the time before is recomputed once, below.
  A task switched off stays off, Flux and all, and nothing is retired. The
  EMS names a task switched off once as `event=influx_schema_task_kept`;
  `influx sync` switches it back on.

After each round the EMS recomputes the downsampled buckets once whenever a
step's Flux is not the one it last recomputed them with — after an update that
carries more fields, or the first time an installation runs this EMS — and
whenever its own round had to create or bring up to date a task of the step (a
task edited by hand, an InfluxDB restored from a backup). It runs each step's
own Flux again over the time the raw bucket still keeps (`retention.raw_days`,
at most 92 days and no longer than the step's own bucket keeps), `1m` first,
then `5m` from it and `1h` from that, one hour of raw data at a time (60
windows for the coarser steps) with a second's pause between pieces, so a chart
wider than six hours shows those fields for that time too. That takes a while
on a small board: 14 days of raw data are some 1,200 queries, a quarter of an
hour or more, and the keeper's next round comes 30 minutes after it ends.
Running the same aggregation again writes the same points, so nothing already
there changes. A step with a task switched off waits, with the steps that read
from it. `data/influx-backfill.json` records, for the InfluxDB it last
recomputed, which Flux each step was recomputed with and how far a running step
has come, so a restart goes on from there. It logs
`event=influx_backfill_started` and `event=influx_backfill_finished` per step;
a failed query is logged as `event=influx_backfill_failed`, and the next round
repeats that piece. Windows older than the raw data reaches stay as they were,
and with `auto_sync` off, which stops the keeper, nothing is recomputed.

It logs what it created or changed as `event=influx_schema_synced`
(`created_buckets=…`, `created_tasks=…`, `updated_buckets=…`,
`updated_tasks=…`), and a failure as
`event=influx_schema_sync_failed` with `attempt` and `retry_in_s`. The first
three failures are expected while a board's InfluxDB starts and are logged at
info level; a long outage is logged once an hour. A token InfluxDB refuses is
named once as `event=influx_schema_sync_not_permitted`, with `status=401` (the
token is unknown — InfluxDB's data was reset or restored) or `status=403` (the
token may not create buckets or tasks).

Every schema write on the host — the EMS's own, `influx sync`, `influx prune`
and the Admin console's — takes one lock, `data/influx-schema.lock`, so two of
them never create the same task side by side. `influx sync` waits up to a
minute for one already running and then stops with a message; the EMS does not
wait and asks again half a minute later. The EMS's sync works on its own thread,
so neither a slow InfluxDB nor a failing sync touches the control loop.

## Runtime behavior and troubleshooting

The EMS controller **never starts or manages Docker containers**. When InfluxDB
is enabled but not reachable, the controller keeps running (telemetry writes are
failure-isolated and retried) and logs an actionable hint rather than failing
silently. Inside the EMS container (bundled mode) it reads:

```text
InfluxDB is enabled but not reachable. To add the bundled InfluxDB, switch
Analytics on in the Admin Console (Settings & devices, Features). Analytics are
optional: set influxdb.enabled=false in config/config.json to run without them.
```

A native EMS names `python3 emsctl.py influx init` instead, and an external InfluxDB names `influx status` through
`docker compose exec ems` in the container. Each kind of writer warning comes
at once, then a minute later, and from then on half as often each time, down to
once an hour; another kind is named at once, and the first successful write ends
every pause, so the next failure is named at once again.

The dashboard's **Analytics** page shows the same guidance when it cannot reach
InfluxDB:

```text
Analytics history is enabled, but InfluxDB is not reachable.
Run: python3 emsctl.py influx init
```

If you see these, run `python3 emsctl.py influx init` (bundled) or check the
`url`/`token` and reachability of your external InfluxDB.

### InfluxDB answers but refuses the writes

A write InfluxDB answered with an error status reached a running database, so
the hint names its answer instead: a refused token (401, 403), a missing raw
bucket (404, which the EMS creates by itself unless `auto_sync` is off), or any
other status with the place InfluxDB logs its cause — `docker logs ems-influxdb`
for the bundled one. The log line carries the start of InfluxDB's answer as
`detail`, which for a 400 or 422 is the whole reason. `influx status` reports whether telemetry is arriving at
all (`raw_latest`, the newest raw point of the last 15 minutes, or of three
write intervals where `raw_write_interval_seconds` is longer), and the Admin
console's **Run the checks** warns when none is — except in simulation, where
the EMS writes no telemetry.

One cause seen on an appliance: the bundled InfluxDB runs as its own user
inside its container and owns `data/influxdb`. Handing that directory to
another user while InfluxDB runs — a recursive `chown` of `data/` — leaves it
unable to open a new WAL segment or shard, and every write is refused with
HTTP 500 and `permission denied` in its log until it restarts. Its image gives
the directory back to its user on every start, so `docker restart ems-influxdb`
ends it; the Admin console's own permission repair leaves `data/influxdb`
alone for this reason.

### Analytics is empty although InfluxDB is reachable

A different fault with a different fix. Each range reads the bucket its query
profile names: 1h and 6h read `<prefix>_raw`, 24h reads `<prefix>_1m`, and the
longer ranges read `<prefix>_5m` and `<prefix>_1h`. A schema that was never
created leaves every range empty; a partial one leaves the short ranges working
and empties the rest, which is easy to miss because the page opens on 24h. Either
way the **Analytics** page says so:

```text
Analytics history is enabled, but a bucket this range reads is missing.
Unless influxdb.auto_sync is off, the EMS creates it by itself; it checks every
half hour. To create it now, use Repair analytics on the Admin console's
Services page, or run: python3 emsctl.py influx sync --safe
```

The message is the EMS's own text, written before the Modern Admin Console:
**Repair analytics** is on its **Services** page.

The EMS also says so without anyone opening the page. Once the telemetry writer
has completed its first write — which proves InfluxDB is reachable and the token
works, and is the earliest point at which a missing bucket can be told apart
from an unreachable server — it checks the planned buckets *and* the
downsampling tasks and logs:

```text
event=influx_schema_incomplete hint=... missing_buckets=ems_1m,ems_5m,ems_1h
```

The tasks are checked beside the buckets because `sync` creates buckets first. A
run that stops in between leaves every bucket in place with nothing filling
them: the query succeeds, the chart is empty, and `influx status` reports no
missing buckets. That case shows up as `missing_tasks=…` in the same event and
is the only signal for it. A task that exists but is `inactive` counts as
missing there, because it fills nothing either.

A bucket that only a `query_profiles` entry names — one that no `downsampling`
entry produces, so no sync will ever create it — is reported separately as
`event=influx_schema_bucket_not_planned`, because there the two halves of the
config disagree and running a sync changes nothing.

The check stops as soon as it reads a complete schema, so a successful
`influx sync` ends it silently. Until then it repeats at most a few times, a
minute apart: a reading taken while a sync is midway through is true at that
instant and wrong a moment later, and treating the first one as final would
leave a false warning standing for as long as the EMS runs.

`python3 emsctl.py influx status` lists them under `missing_buckets` alongside
an empty `tasks`. The usual causes are a schema sync that ran while InfluxDB was
still starting, and an install path that never ran one. With `auto_sync` on,
the EMS settles both within minutes of InfluxDB answering
([The EMS keeps the schema in place](#the-ems-keeps-the-schema-in-place)); a
sync run by hand against a container that is already up succeeds at once. Note that the downsampling tasks
aggregate forward from the moment they are created; with `auto_sync` on, the
EMS then recomputes the time before from the raw data it keeps, piece by piece,
so the longer ranges fill in over the following minutes to an hour rather than
at once.

For a native EMS against bundled Docker InfluxDB, `influx init` is normally
enough: the runtime then resolves `host_url` plus the secret-file token on its
own, with no manual `export INFLUXDB_TOKEN`. If the hint persists after a
successful `emsctl influx status`, confirm the bundled container actually
publishes its port to the host loopback (`host_url`, default
`http://127.0.0.1:8086`) and that the EMS is not unexpectedly detected as
running inside a container (it honors an `EMS_IN_CONTAINER` override).

### Battery cell voltages

Each pack of a device the EMS controls that reports its cell voltages, its
power, its state, its temperature, its charge, its voltage or its current writes one `battery_pack` point per cycle while the device's
telemetry is current (a state held past its last read writes none), tagged
`device` and `pack` (numbered from 1, see
[the Devices page](../dashboard.md#devices-page)), with `cell_min_v` and
`cell_max_v` in volts, `power_w`, the pack's own `packData[].power` in whole
watts, `state`, 0 idle, 1 charging, 2 discharging, and `temp_c`, the pack's
`packData[].maxTemp` in °C, read like the device's `temp` (see [The device
temperature up to v0.10.0](#the-device-temperature-up-to-v0100)); a value the
pack does not report, or one outside -60 to 120 °C, is left out; and `soc`, the
pack's own `packData[].socLevel` in percent (0 to 100, anything else left out),
beside the one level the device reports for all its packs as `soc`; and
`voltage_v`, the pack's `packData[].totalVol`, its voltage across all its
cells, in volts (5 to 120 V, anything else left out). The sign of `power_w` is
not a direction (a 16-bit value Zendure sends as 32768–65535 is stored as the
negative number it encodes); `state` names the direction, as the dashboard
reads it. `flow_w` and `current_a` carry it: the size of `power_w` and of
`packData[].batcur` (tenths of an amp, in amps), positive while the pack
charges and negative while it discharges, as the history keeps the battery's
power; 0 for an idle pack reporting 0, left out where `state` names no
direction. `cell_spread_v` is `cell_max_v` less `cell_min_v` of the same
reading: a window's lowest and highest cell come from different times, so
their gap would count a charge that lifts every cell as cells drifting apart.
Over MQTT it is left out while the two come from different change reports.

The device's own battery voltage, `BatVolt`, is `voltage` on `zendure_device`,
left out where the device reports none rather than written as 0 V; an E3/DC,
OpenDTU, AhoyDTU or EZ1 device writes none.

`power_w` and `state` stay in the raw bucket (`retention.raw_days`, 14 days by
default). A window's mean of a power without a direction means nothing once the
direction changes inside it. `temp_c`, `soc`, `voltage_v`, `current_a` and `flow_w` go on into the
downsampled buckets through the battery task, each with its window's mean, and
`cell_spread_v` with its window's maximum
(see [A battery in the cold](#a-battery-in-the-cold)).

Each downsampling step has a second task for them, `<prefix>-downsample-<target>:cells`
beside `<prefix>-downsample-<target>`, which carries each window's lowest
`cell_min_v` and highest `cell_max_v` into the `1m`, `5m` and `1h` buckets
rather than their means, so a dip of a few minutes still shows in a 30-day
chart; Analytics reads them the same way. Being tasks of their own, they reach
an installation that already has its schema without anyone asking: the EMS's
safe sync ([The EMS keeps the schema in
place](#the-ems-keeps-the-schema-in-place)) creates a task that is missing, and
until it has, `influx status` and the EMS log name them under `missing_tasks`.
The cell history in the downsampled buckets reaches back as far as the raw
data once the EMS has recomputed them.

### A battery in the cold

Each `zendure_device` point also carries the battery's condition as the
device reports it, a value it does not report left out: `heat_state`
(`heatState`, 1 while the battery heating is on), `low_temp`
(`lowTemperature`, 1 while a pack is too cold), `error_flag` (`is_error`),
`charge_avail_w` and `discharge_avail_w` (`chargeAvailPower` and
`dischargeAvailPower`, what the battery accepts now, in watts), `derate`
(`derateFlag`) and `input_limit_w` (`inputLimit`, the AC charge limit). Beside
them the EMS writes what it decided for the device in that cycle:
`winter_target`, the minimum SoC winter mode plans, only while winter mode is
on, `winter_hold`, 1 while winter mode keeps the device's PV for its battery
([PV charges the battery first](../winter-mode.md#pv-charges-the-battery-first),
shown as *Battery first*),
and `ac_input`, 1 while its AC role is charging, as the EMS commands it or
follows a charge the firmware started. A yes/no is written as 1 or 0, as the history serves no
booleans.

A third task per step, `<prefix>-downsample-<target>:battery`, carries them and
the pack temperature `temp_c`, the pack charge `soc` and the pack's
`voltage_v`, `current_a`, `flow_w` and `cell_spread_v` into the `1m`, `5m` and `1h` buckets: a state
with each window's maximum, so a window in which the heating ran at all shows
it on, and a chart that thins a long range keeps it the same way, and so the
widest cell spread; the
temperatures, the packs' voltages, currents and power and what the battery
accepts with their mean; the winter target
with its last value, one pipeline per reducer, so the task reads the source
bucket three times rather than once per field. Like the cell task it reaches an installed
system by itself, and their history in the downsampled buckets reaches back as
far as the raw data once the EMS has recomputed them.

An installation that created the battery task from a build before the pack's
`soc`, `voltage_v`, `current_a`, `flow_w` and `cell_spread_v` joined it (a
development build) gets the current task from the EMS's safe sync once it runs
the new build, and the downsampled buckets are then recomputed from the raw
data as far as it reaches ([The EMS keeps the schema in place](#the-ems-keeps-the-schema-in-place)).

### PV inputs

`solar1` … `solar4` on `zendure_device` are written only for the inputs a
device's report carries: a Zendure report's `solarPower1` … `solarPower4`, an
external device's keys of the same name, an OpenDTU's strings. A reported 0 is
kept; an input the report does not carry is left out rather than written as 0,
and so is one the device's entry names in
[`unused_pv_inputs`](configuration.md#device-settings), an input with no module.
An E3/DC writes `solar1` and `solar2`, the two strings its built-in inverter reports, whenever
its tile reads that inverter. Points written before this carry 0
for the inputs a device does not have. An external device records only the
values it sends (`output`, `solar`, `solarN`, `pack_in`/`pack_out`, `soc`),
rather than 0 for the rest, and its strings' sum as `solar` when it sends no
total; every other device writes `solar` and its other fields as before.

### The device temperature up to v0.10.0

The raw `temp` field holds the device temperature in °C. Zendure devices report
it in tenths of a kelvin (`hyperTmp`, `(value - 2731) / 10`); releases up to
v0.10.0 divided by 100, so 13.0 °C was stored as 28.61 and 0 °C as 27.31. A
device that reports no temperature now writes no `temp` point, where up to
v0.10.0 it, and every E3/DC (`source=e3dc`), wrote `0`; nor does one that
reports a value outside -60 to 120 °C, which up to v0.10.0 was stored divided
by 100 like any other.

To convert history written before the upgrade, take the `source=zendure` points
from before the upgrade time whose value lies between 21.31 and 39.31 (-60 to
120 °C in the old scale) and apply `°C = (stored - 27.31) * 10`; the others,
the `0` placeholders among them, are not readings and are best dropped. The
same holds for the `1m`, `5m` and `1h` buckets, except for windows that contain
such a value or straddle the upgrade, where old and new scales are averaged
together; recompute those from the converted raw points or leave them out.

## Migration from `develop/influxdb/`

Earlier versions only shipped a development compose file under
`develop/influxdb/`. That path still exists for the developer capture workflow,
but the supported deployment assets are now under `deploy/docker/`. To migrate:

- use `deploy/docker/compose.influxdb.yml` and `deploy/docker/influxdb.env`
  instead of the `develop/influxdb/` equivalents,
- let `emsctl.py influx sync` manage buckets and tasks instead of importing the
  developer Flux task files manually.

Existing developer captures under `develop/influxdb/` are unaffected.

# Config Layout

All supported setups converge on one standard layout in the install root:

```text
./config/config.json      your setup (local, git-ignored)
./data/                   runtime state, dashboard history, optional analytics
./docker-compose.yml      Docker/Admin deployments
```

The versioned template lives at:

```text
./config/config.template.json
```

## Standard vs legacy

Every setup (Admin, Docker, and developer) keeps its config at
`config/config.json`, and since v0.11.0 that is the only place the EMS reads.
Native checkouts set up before 2026-07-05 used a root `config.json`: the first
time the EMS starts, it moves a root `config.json` into `config/` and keeps the
old file as `config.json.moved-to-config`. Until then `emsctl` reads the root
file where it is, says so on stderr and moves nothing; `emsctl diagnose`
reports it as `config_at_install_root`. A simulation, replay or self-test moves
nothing and, until the move, runs with the safe default config. A
`config/config.json` already there was the one older releases read too, so a
root file beside it stays untouched. An explicit `--config` or
`EMS_CONFIG_FILE` moves nothing. A backup of a root config restores into
`config/config.json` once the installation keeps its config there.

`./config/config.template.json` is the canonical template shipped in the
repository. Template resolution prefers it and falls back to a legacy root
`./config.template.json` (kept only for older installs) and, inside the Docker
image, to `/app/config.template.json` (copied from the canonical file at build
time).

The committed template is generated from `ems/config_catalog.py`. Change the
catalog, not the generated JSON, when adding defaults, comments, variants, or
configuration metadata. Regenerate and verify it with:

```bash
python tools/build_config_template.py
python tools/build_config_template.py --check
```

## Legacy migration states

Tools classify how the two locations coexist so they never overwrite an
existing config silently:

| State | Meaning |
| --- | --- |
| `none` | No config yet; new setups create `config/config.json`. |
| `legacy_root_only` | Only `./config.json` exists (a native checkout). It can be used as the source for the standard layout; the active Docker/Admin config should live at `config/config.json`. |
| `standard_only` | Only `config/config.json` exists (the standard layout). |
| `both_same` | Both exist with identical contents (e.g. mid-migration). |
| `both_different` | Both exist and differ; the standard `config/config.json` is the active Docker/Admin config. |

## Migrating a legacy root config

The root `./config.json` is treated as a **legacy source**. When Admin detects a
`legacy_root_config` install, its **System** page (and the assistant's first
step) offers **Move the settings**, a first maintenance step that migrates it
into the standard layout:

```text
Source: ./config.json
Target: ./config/config.json
```

The migration is copy-only and non-destructive. It validates the source is a
JSON object, backs it up (under `./data/admin/backups/config/`), writes
`config/config.json` atomically, and never deletes `./data/`, never removes the
legacy source, never creates symlinks, and never overwrites an existing
`config/config.json` without explicit confirmation. After migration,
`config/config.json` is the active Docker/Admin config.

There is no automatic symlink migration. To move an existing native config into
the standard layout by hand instead, copy it explicitly:

```bash
mkdir -p config
cp config.json config/config.json
```

`config init` writes no second config beside a legacy `config.json`: while only
the root file exists it edits that file where it is, and it refuses when
`--config` or `EMS_CONFIG_FILE` names `config/config.json`; the next EMS start
moves the root file there. Should that start move it while an emsctl command
runs, the command writes nothing and asks to be run again.

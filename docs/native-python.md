# Native Python Setup

Docker is recommended for normal users. Native Python remains supported for
developers, manual installs, local debugging, and service-manager setups where
you want to control the Python environment yourself.

## Requirements

- Python 3.11 or newer
- network access from this host to the grid meter
- network access from this host to each Zendure device
- Zendure device IP address and serial number
- grid meter type and IP address

## Install Python Dependencies

Debian / Ubuntu / Raspberry Pi OS:

```bash
sudo apt update
sudo apt install python3 python3-venv python3-pip
```

openSUSE:

```bash
sudo zypper install python3 python3-pip python3-virtualenv
```

Create and use a virtual environment from the repository checkout:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

## Create Config

New setups use the standard `config/config.json` layout. The setup assistant
writes it from the template with your answers; at a terminal it reads each
device's serial number and model from the device, offers a read-only connection
test and sets the dashboard password
([Config Commands](cli.md#config-commands)):

```bash
mkdir -p config data
python3 emsctl.py config init
```

Or copy the template and edit your local copy by hand:

```bash
mkdir -p config data
cp config/config.template.json config/config.json
nano config/config.json
```

Set real grid meter and Zendure values, then review the power limits and the
devices' SoC limits. Template placeholder values force safe mode until
replaced.

Older checkouts may still have a root `config.json`. v0.11.0 reads only
`config/config.json`: the next EMS start that names no config file moves the
root file there (it stays beside as `config.json.moved-to-config`); until then
emsctl and `emsctl diagnose` read the waiting file where it is, name it, and
move nothing. See
[Config Layout](user/config-layout.md).

## Two Files: Installation and Operation

Every setting lives in one of two files
([settings-operation-store.md](developer/settings-operation-store.md)):

| | `config/config.json` | `data/runtime-state.json` |
| --- | --- | --- |
| Holds | the installation: grid meter, devices and their connections, credentials, write gates, power limits, ports, paths, dashboard | the operation: control on or off, minimum output, grid targets, winter, battery care, AC charging, full-charge assist, control tuning, the forecast, each device's switches |
| Changed with | an editor, `emsctl config init`, the Admin Console | `emsctl set` and the named emsctl commands, the dashboard, schedules, the Admin Console |
| Takes effect | at the next EMS start | at the running EMS's next cycle |

There is no template for `runtime-state.json`; the EMS writes it. The two files
come about like this:

1. The template carries every value, the operating ones too. Before the first
   start they are starting values: set them in `config.json` or answer them in
   `config init`.
2. The first EMS start, a `--dry-run` one too, creates `data/runtime-state.json`
   from them and the built-in defaults. A file an EMS start first writes while
   template placeholders remain is marked, and the first start without them
   builds it afresh from `config.json`.
3. The first live start that may write the config (not `--dry-run`, and
   `config_upgrade.on_startup` not `disabled`) removes the operating values
   from `config.json`, behind a backup, and logs "Operating values moved".
4. From then on the EMS runs the runtime state's values. An operating value
   edited into `config.json` by hand is not taken: the EMS keeps the running
   one, and such a live start names both in its log and removes the file's
   copy again. `emsctl config upgrade` never adds one back.

So once `data/runtime-state.json` exists, set operating values with emsctl or
on the dashboard, not in `config.json`. An emsctl runtime command (`status`,
`set`, `system ...`) creates that file early too, from the config as it is
then.

You need not remember which file holds a setting: `emsctl settings` lists every
operating value, `emsctl get <name>` shows any setting and the file that holds
it, and `emsctl set <name> <value>` changes an operating value or names the
place in `config.json` for an installation value
([Settings by name](cli.md#settings-by-name)).

```bash
python3 emsctl.py settings
python3 emsctl.py get grid_meter.ip
python3 emsctl.py set system.output_control.ramp_up_w_per_cycle 400
```

## First Checks

Run local diagnostics:

```bash
python3 emsctl.py diagnose
```

Run a no-write validation if desired:

```bash
python3 -B ems-solarflow-api-control.py --dry-run --once
```

Run preflight:

```bash
python3 -B ems-solarflow-api-control.py --preflight
```

Use hardware diagnostics only when you are ready for read-only probes to the
configured local devices and meter:

```bash
python3 emsctl.py diagnose --hardware
```

## Start EMS

Run a bounded live test first:

```bash
python3 -B ems-solarflow-api-control.py --duration 120
```

Then start the normal loop:

```bash
python3 -B ems-solarflow-api-control.py
```

## Dashboard Without Docker

The dashboard needs no Docker and no frontend build: with `dashboard.enabled`
(on in the template) the EMS serves it itself, from the built pages in the
repository, on port `8080` (`dashboard.port`). It accepts changes only after a
login, so set its password once (`config init` offers it at a terminal):

```bash
python3 emsctl.py dashboard set-password
```

Then open `http://<ems-host>:8080`. Only the Admin Console needs Docker.
InfluxDB analytics are optional; the dashboard keeps its own history in SQLite.

If you keep the config somewhere else, pass it explicitly:

```bash
python3 -B ems-solarflow-api-control.py --config /path/to/config.json
python3 emsctl.py --config /path/to/config.json diagnose
```

## Run As A Service

After a successful bounded live run, use your preferred service manager. Keep
the working directory set to the repository root, or pass `--config` with an
absolute path.

This repository includes a starting systemd template:

```text
ems-solarflow.service.template
```

Copy it to your local service location and adjust `User`, `WorkingDirectory`,
and `ExecStart` for your installation.

## Useful Native CLI Commands

```bash
python3 emsctl.py status
python3 emsctl.py settings
python3 emsctl.py get <name>
python3 emsctl.py set <name> <value>
python3 emsctl.py interactive
python3 emsctl.py diagnose
python3 emsctl.py diagnose --deep
python3 emsctl.py diagnose --control
python3 emsctl.py diagnose --control-quality --sample-seconds 60
python3 emsctl.py backup create
python3 emsctl.py config upgrade --dry-run
python3 emsctl.py config upgrade
```

Native backups are stored in `data/backups/` by default.

More CLI details: [cli.md](cli.md).

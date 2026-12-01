# Developer Setup

Only for development, debugging and contributing from a Git checkout with a local
Python environment. This is not the normal user path — for a home install, use
the [Admin Console](../user/admin-setup.md) or the
[appliance image](../user/appliance/index.md).

## Layout

```text
Config:  ./config/config.json
Data:    ./data/
```

New developer setups use the standard `config/config.json` layout. Older
checkouts may still have a root `config.json`: the next EMS start moves it to
`config/config.json`, see [Config Layout](../user/config-layout.md).

## Steps

Everything in this section runs without Docker: the EMS, emsctl and the
dashboard. Only the Admin Console needs Docker.

```bash
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt

mkdir -p config data
python3 emsctl.py config init
```

`config init` writes `config/config.json` from the template with your answers;
at a terminal it reads each device's serial number and model from the device,
offers a read-only connection test and sets the dashboard password. To edit
by hand instead, `cp config/config.template.json config/config.json`.

Then validate, run once for real and start:

```bash
python3 emsctl.py diagnose
python3 -B ems-solarflow-api-control.py --dry-run --once
python3 -B ems-solarflow-api-control.py --duration 120
python3 -B ems-solarflow-api-control.py
```

The dashboard runs inside the EMS process on port 8080
(`dashboard.enabled`, on in the template); it accepts changes after
`python3 emsctl.py dashboard set-password`.

## Two Files

`config/config.json` is the installation: meter, devices, connections, write
gates, power limits, ports. Edit it, or run `config init` again; it is read at
the next EMS start. `data/runtime-state.json` is the operation: every value
changed while the EMS runs, taken at its next cycle. There is no template for
it: the first EMS start creates it from the starting values in `config.json`,
and the first live start removes those from `config.json`. From then on an
operating value edited into `config.json` is not taken.

You need not know which file holds a setting. `settings` lists every operating
value with its range and default, `get` shows any setting and the file that
holds it, and `set` changes an operating value through the same checks as the
dashboard, refusing an installation value with its place in `config.json`:

```bash
python3 emsctl.py settings
python3 emsctl.py get grid_meter.ip
python3 emsctl.py set winter.months 11,12,1,2
```

Full detail: [../native-python.md](../native-python.md),
[Settings by name](../cli.md#settings-by-name) and
[development.md](development.md). Layout and legacy migration:
[config-layout.md](../user/config-layout.md).

## Build the Admin Console from source

Normal users should use the published Admin Console installer from the README
(`install-admin-console.sh`, see [admin-setup.md](../user/admin-setup.md)). This
section is for source checkout, local development, tests and debugging.
Contributors can build and run the Admin Console image from a Git checkout:

```bash
git clone https://github.com/basecubedev/ems-solarflow-api-control.git
cd ems-solarflow-api-control
deploy/admin/start-admin-setup.sh
```

Then open `http://127.0.0.1:8090`. Add `--hostnet` for LAN discovery or
`--discovery-only` for the restricted, no-Docker-socket preview. This launcher
builds the image locally from the checkout; the installer path uses the published
`ghcr.io/basecubedev/ems-solarflow-admin` image. Full technical reference:
[../admin-discovery.md](../technical/admin-discovery.md).

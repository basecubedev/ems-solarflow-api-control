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

```bash
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt

mkdir -p config data
cp config/config.template.json config/config.json
nano config/config.json
```

Or run the guided assistant, which writes `config/config.json`:

```bash
python3 emsctl.py config init
```

Then validate:

```bash
python3 emsctl.py diagnose
python3 -B ems-solarflow-api-control.py --dry-run --once
```

Full detail: [../native-python.md](../native-python.md) and
[../development.md](development.md). Layout and legacy migration:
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

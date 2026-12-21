# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Build the dashboard demo the documentation website serves at ``dashboard-demo/``.

The demo is the real dashboard, built by ``npm run build:dashboard-demo`` from
``frontend/dashboard-demo/`` with relative addresses, beside the answers of the
local preview (``scripts/serve_dashboard_preview.py``) written out as files. A
browser on GitHub Pages has no EMS to ask, so ``frontend/dashboard-demo/
answers.js`` answers the dashboard's requests from those files, on a clock held
at the demo's instant, and refuses every change.

Usage:
    npm run build:dashboard-demo
    python3 scripts/build_dashboard_demo.py build/docs-site/dashboard-demo
    python3 scripts/build_dashboard_demo.py --serve 8768

The destination must not exist yet; the Vite output is read from
``build/dashboard-demo`` (``--build``). ``--serve`` builds into a temporary
directory instead and serves it on loopback under the path the website gives
it, ``/<project>/dashboard-demo/``, until it is stopped: the browser tests read it there. Nothing here reaches beyond loopback:
the preview server is started on an ephemeral port of 127.0.0.1 and stopped.
See docs/developer/docs-site.md.
"""

import argparse
import copy
import functools
import json
import shutil
import sys
import tempfile
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

import dashboard_demo_day as day  # noqa: E402
import dashboard_preview_data as preview_data  # noqa: E402
import serve_dashboard_preview as preview  # noqa: E402
from dashboard.static_files import SHARED_ROOT_FILES  # noqa: E402
from dashboard_preview_data import (  # noqa: E402
    DIAGNOSE_PROFILES,
    PREVIEW_WINTER_DEVICE_SERIES,
    _PREVIEW_BATTERY_STATES,
    _PREVIEW_BATTERY_VALUES,
    _PREVIEW_PACK_SERIES,
)
from forecast_preview_data import forecast_answers, forecast_series, forecast_status  # noqa: E402

DEFAULT_BUILD = ROOT / "build" / "dashboard-demo"

# The demo's instant: the day the documentation's screenshots show, at 14:00
# in Berlin, when WR1 is full and WR2 charges from its PV, and after the
# scheduler's clock floor (ems/scheduler.py CLOCK_FLOOR), so the example
# schedules read as due rather than as a clock not yet set.
DEMO_NOW = day.local(14, 0).timestamp()
LIVE_MINUTES = 45
HISTORY_STEP = 300
CONSUMER_NAMES = {"fridge": "Fridge", "office": "Office", "washer": "Washing machine", "dishwasher": "Dishwasher"}
DEMO_DAY = "2026-10-21"
PREVIEW_CSRF = "preview-csrf-token"
EXAMPLE_RULES = (
    {
        "name": "Evening: at most 600 W",
        "target": {"scope": "system"},
        "action": {"id": "total_output_limit", "value": 600},
        "when": {"start": f"{DEMO_DAY}T18:00", "repeat": {"freq": "daily"}},
    },
    {
        "name": "Morning: back to 800 W",
        "target": {"scope": "system"},
        "action": {"id": "total_output_limit", "value": 800},
        "when": {"start": f"{DEMO_DAY}T06:00", "repeat": {"freq": "daily"}},
    },
)
STATIC_DIR = ROOT / "dashboard" / "static"
DATA_DIR = "demo-data"
# The demo's directory of the website. docs/ has a demo/ of its own (the
# install animation), which Zensical copies to the same place.
SITE_DIR = "dashboard-demo"

# The preview scenario the server is asked for; its snapshot and history are
# replaced by the day's (dashboard_demo_day.py).
SCENARIO = "normal"
DATA_FILE = "day.json"

DEMO_AUTH = {
    "auth_configured": True,
    "authenticated": True,
    "csrf_token": "demo",
    "write_mode_available": True,
    "write_mode_active": True,
}

PLAIN_GETS = (
    "/api/ui-config",
    "/api/runtime",
    "/api/analytics/status",
    "/api/maintenance/status",
    "/api/storage",
    "/api/maintenance/backups",
    "/api/maintenance/config-upgrade",
    "/api/schedule",
    "/api/logs",
)

# Reads the dashboard sends as a POST, by the backup they name, and the
# preview scenario whose session is the signed-out one.
READS_BY_FILE = ("/api/maintenance/backups/inspect", "/api/maintenance/backups/restore-plan")
SIGNED_OUT_SCENARIO = "auth-readonly"

WEATHER_RANGES = ("24h", "48h", "7d")
ACCURACY_RANGES = ("7d", "30d", "90d", "365d")
EFFICIENCY_RANGES = ("30d", "90d", "365d")
PACKS = range(1, 5)

# The two root addresses the shared page for an old browser names, written
# relative so they resolve under the demo's path.
FALLBACK_REDIRECT = 'window.location.replace("/unsupported.html")'
UNSUPPORTED_STYLES = 'href="/unsupported.css"'


def component(text):
    """A series id part encoded as the dashboard's encodeURIComponent does."""

    return quote(str(text), safe="-_.!~*'()")


def _stamp(moment):
    return moment.astimezone(timezone.utc).isoformat()


def _period(stats, states, price):
    """A period card's figures from the day's states."""

    sums = day.totals(states)
    kwh = {key: round(value / 1000, 2) for key, value in sums.items()}
    stats.update({
        "inverter_output_wh": round(sums["output"], 1),
        "inverter_output_kwh": kwh["output"],
        "savings_value": round(kwh["output"] * price, 2),
        "peak_output_w": round(sums["peak"]),
    })
    for channel, key in (("grid_import", "import"), ("grid_export", "export"), ("battery_charge", "charge"),
                         ("battery_discharge", "discharge"), ("pv_yield", "pv"), ("home_consumption", "home")):
        stats["channels"][channel] = {"wh": round(sums[key], 1), "kwh": kwh[key]}
    stats["ratios"]["self_sufficiency"] = round(1 - sums["import"] / sums["home"], 3) if sums["home"] else 0.0


def day_story():
    """The preview scenario whose snapshot, history, today and yesterday are the day's, and the live frames."""

    states = day.simulate(datetime.fromtimestamp(DEMO_NOW + LIVE_MINUTES * 60, timezone.utc))
    built = preview_data.build_scenario(SCENARIO, now=DEMO_NOW)
    devices = built["snapshot"]["devices"]
    devices["WR2"]["hardware"] = {**devices["WR2"]["hardware"], "pv": False}
    built["runtime"]["ac_charge_control"]["enabled"] = True
    for entry in built["runtime"]["devices"].values():
        entry["ac_charge_enabled"] = True
    switches = {"devices": list(devices), "charge": {"enabled": True, "devices": list(devices)}, "discharge": {"devices": list(devices)}}
    stats = built["snapshot"]["energy_stats"]
    price = stats["price_per_kwh"]
    today = day.local(0, 0)
    _period(stats["today"], [state for state in states if today <= state["time"] and state["time"].timestamp() <= DEMO_NOW], price)
    _period(stats["yesterday"], [state for state in states if state["time"].day == 20], price)
    built = preview_data._with_consumers(built)

    def snapshot(state):
        shaped = {name: day.device_fields(devices[name], state["devices"][name]) for name in devices}
        snap = preview_data._snapshot(shaped, grid_power_w=state["grid"])
        allocated = round(sum(max(0.0, shaped[name]["allocated_target_w"]) for name in shaped))
        snap["control_explain"].update({
            "filtered_load_w": round(state["measured"]),
            "requested_total_w": round(state["requested"]),
            "effective_target_total_w": round(state["requested"]),
            "allocated_target_total_w": allocated,
            "commanded_total_w": allocated,
            "notes": [],
        })
        consumers = {key: {"name": CONSUMER_NAMES[key], "online": True, "power_w": value} for key, value in state["consumers"].items()}
        total = round(sum(state["consumers"].values()), 1)
        snap.update({
            "timestamp": _stamp(state["time"]),
            "energy_stats": stats,
            "ac_switches": switches,
            "consumers": consumers,
            "consumer_total_w": total,
            "home_other_w": round(snap["home_load_w"] - total, 1),
        })
        return snap

    def at(state):
        return state["time"].timestamp()

    per_interval = HISTORY_STEP // day.STEP
    ends = [index for index, state in enumerate(states) if DEMO_NOW - 86400 <= at(state) <= DEMO_NOW and int(at(state)) % HISTORY_STEP == 0]
    history = [day.averaged(states[max(0, end - per_interval + 1):end + 1]) for end in ends]
    live = [state for state in states if DEMO_NOW <= at(state) <= DEMO_NOW + LIVE_MINUTES * 60]
    built["history"] = [snapshot(state) for state in history]
    frames = [snapshot(state) for state in live]
    built["snapshot"] = frames[0]
    return built, frames, history


def _diff(base, other):
    """What of ``other`` differs from ``base``: nested objects by key, everything else whole."""

    if isinstance(base, dict) and isinstance(other, dict):
        changed = {key: _diff(base.get(key), value) for key, value in other.items() if base.get(key) != value}
        return changed
    return other


def live_data(frames):
    base = plain(frames[0])
    return {"start": instant(DEMO_NOW), "step_seconds": day.STEP, "base": base, "frames": [_diff(base, plain(frame)) for frame in frames]}


def _device_columns(series, states):
    """The lines the preview draws by formula for its battery view, from the day: per device and in all."""

    fields = ("pv", "output", "battery", "soc", "ac_charge")
    for key in list(series):
        base, _, device = key.partition("@")
        if base not in fields:
            continue
        if device:
            series[key] = [state["devices"][device][base] for state in states]
        elif base == "soc":
            series[key] = [round(sum(entry["soc"] for entry in state["devices"].values()) / len(state["devices"]), 1) for state in states]
        elif base == "pv":
            series[key] = [state["pv"] for state in states]
        else:
            series[key] = [round(sum(entry[base] for entry in state["devices"].values()), 1) for state in states]


def series_ids(built):
    """Every series id the dashboard can ask the history for on the day."""

    devices = list(built["snapshot"]["devices"])
    consumers = sorted({name for item in built["history"] for name in (item.get("consumers") or {})})
    battery = [*_PREVIEW_BATTERY_STATES, *_PREVIEW_BATTERY_VALUES]
    battery += [f"{kind}:{pack}" for kind in _PREVIEW_PACK_SERIES for pack in PACKS]
    per_device = [*battery, *PREVIEW_WINTER_DEVICE_SERIES]
    ids = list(preview.PreviewHandler._SERIES_FIELDS)
    ids += [f"consumer:{component(name)}" for name in consumers]
    ids += battery
    ids += list(PREVIEW_WINTER_DEVICE_SERIES)
    ids += [f"{base}@{component(device)}" for base in per_device for device in devices]
    return list(dict.fromkeys(ids))


def forecast_queries():
    """The forecast series the dashboard asks for, by the view's parameters."""

    queries = [{"view": "today"}, {"view": "unused"}, {"view": "plant"}]
    queries += [{"view": "weather", "range": value} for value in WEATHER_RANGES]
    queries += [{"view": "accuracy", "range": value} for value in ACCURACY_RANGES]
    queries += [{"view": "efficiency", "range": value} for value in EFFICIENCY_RANGES]
    model = forecast_answers(DEMO_NOW)["model"]
    for device in model.devices():
        for name in model.inputs.get(device, []):
            queries.append({"view": "plant", "device": device, "input": name})
    return queries


class Preview:
    """The local preview on an ephemeral loopback port, for as long as the export runs."""

    def __init__(self, built):
        self.built = built

    def __enter__(self):
        self.original = preview.build_scenario
        self.server = None
        preview.build_scenario = self.scenario
        try:
            self.server = preview.start_server(host="127.0.0.1", port=0, fixed_now=DEMO_NOW)
            self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
            for rule in EXAMPLE_RULES:
                self.post("/api/schedule/rules", {"rule": rule})
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_exc):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        preview.build_scenario = self.original

    def scenario(self, name=SCENARIO, *args, **kwargs):
        """The day for the demo's own scenario, the preview's for any other."""

        if name == SCENARIO:
            return copy.deepcopy(self.built)
        return self.original(name, *args, **kwargs)

    def post(self, path, body, scenario=None):
        headers = {"Content-Type": "application/json", "X-CSRF-Token": PREVIEW_CSRF}
        if scenario:
            headers["Cookie"] = f"{preview.SCENARIO_COOKIE}={scenario}"
        request = Request(f"{self.base}{path}", data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
        with urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def get(self, scenario, path, params=None):
        query = f"?{urlencode(params)}" if params else ""
        request = Request(f"{self.base}{path}{query}", headers={"Cookie": f"{preview.SCENARIO_COOKIE}={scenario}"})
        with urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))


def plain(payload):
    """A payload as the preview sends it: through JSON once."""

    return json.loads(json.dumps(payload))


def forecast_data():
    """The forecast's answers on the demo's instant; the preview's routes keep their own."""

    answers = [{"path": "/api/forecast", "params": {}, "body": plain(forecast_status(DEMO_NOW))}]
    for query in forecast_queries():
        body = forecast_series({name: [value] for name, value in query.items()}, now=DEMO_NOW)
        answers.append({"path": "/api/forecast/series", "params": query, "body": plain(body)})
    return answers


def day_data(server, built, frames, history, forecast):
    """The day's answers, each with the path and the parameters it was asked with."""

    scenario = SCENARIO

    asked = [(path, {}) for path in PLAIN_GETS]
    asked += [("/api/diagnose", {"profile": profile}) for profile in DIAGNOSE_PROFILES]
    answers = [{"path": path, "params": params, "body": server.get(scenario, path, params)} for path, params in asked]
    answers += forecast
    for backup in server.get(scenario, "/api/maintenance/backups")["items"]:
        for path in READS_BY_FILE:
            body = server.post(path, {"file": backup["name"]}, scenario)
            answers.append({"path": path, "params": {"file": backup["name"]}, "body": body})
    everything = {"series": ",".join(series_ids(built))}
    series = {name: server.get(scenario, path, everything) for name, path in (("history", "/api/history/series"), ("analytics", "/api/analytics/series"))}
    for answer in series.values():
        _device_columns(answer["series"], history)
    return {
        "now": instant(DEMO_NOW),
        "live": live_data(frames),
        "auth": {"signedIn": dict(DEMO_AUTH), "signedOut": server.get(SIGNED_OUT_SCENARIO, "/api/auth/status")},
        "answers": answers,
        "series": series,
    }


def instant(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace("+00:00", "Z")


def write_json(path, payload):
    path.write_text(json.dumps(payload, separators=(",", ":"), sort_keys=True), encoding="utf-8")


def relative(path, address):
    """Write the one root address a copied file names relative to the demo's page."""

    text = path.read_text(encoding="utf-8")
    if text.count(address) != 1:
        raise SystemExit(f"{path.name} no longer names {address} the way the demo rewrites it")
    path.write_text(text.replace(address, address.replace('"/', '"./')), encoding="utf-8")


def build(destination, vite_output=DEFAULT_BUILD):
    """Write the whole demo into ``destination``, which must not exist yet."""

    destination = Path(destination)
    vite_output = Path(vite_output)
    if not (vite_output / "index.html").is_file():
        raise SystemExit(f"{vite_output} holds no demo build: run `npm run build:dashboard-demo` first")
    if destination.exists():
        raise SystemExit(f"{destination} exists already; the demo is written into a new directory")
    try:
        write(destination, vite_output)
    except BaseException:
        shutil.rmtree(destination, ignore_errors=True)
        raise
    return destination


def write(destination, vite_output):
    """Copy the Vite output into the new destination and write the answers beside it."""

    shutil.copytree(vite_output, destination)
    for name in sorted(SHARED_ROOT_FILES):
        shutil.copyfile(STATIC_DIR / name, destination / name)
    relative(destination / "fallback.js", FALLBACK_REDIRECT)
    relative(destination / "unsupported.html", UNSUPPORTED_STYLES)
    data = destination / DATA_DIR
    data.mkdir()
    forecast = forecast_data()
    built, frames, history = day_story()
    with Preview(built) as server:
        write_json(data / DATA_FILE, day_data(server, built, frames, history, forecast))


def site_path():
    """The path the website serves the demo at: the site's own path, then ``SITE_DIR/``."""

    site_url = tomllib.loads((ROOT / "zensical.toml").read_text(encoding="utf-8"))["project"]["site_url"]
    return f"{urlparse(site_url).path.rstrip('/')}/{SITE_DIR}/"


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, _fmt, *_args):
        return


def serve(port, vite_output=DEFAULT_BUILD):
    """Build the demo into a temporary directory and serve it on loopback until stopped."""

    with tempfile.TemporaryDirectory(prefix="ems-dashboard-demo-") as root:
        build(Path(root) / site_path().strip("/"), vite_output)
        handler = functools.partial(QuietHandler, directory=root)
        with ThreadingHTTPServer(("127.0.0.1", int(port)), handler) as server:
            print(f"http://127.0.0.1:{port}{site_path()}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("destination", nargs="?", help="the new directory the demo is written into")
    parser.add_argument("--build", default=str(DEFAULT_BUILD), help="the Vite output of npm run build:dashboard-demo")
    parser.add_argument("--serve", metavar="PORT", help="build into a temporary directory and serve it on 127.0.0.1:PORT")
    args = parser.parse_args(argv)
    if args.serve:
        serve(args.serve, args.build)
        return
    if not args.destination:
        parser.error("name the destination, or --serve a port")
    print(build(args.destination, args.build))


if __name__ == "__main__":
    main()

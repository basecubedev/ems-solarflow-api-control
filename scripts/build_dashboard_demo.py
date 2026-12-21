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

import serve_dashboard_preview as preview  # noqa: E402
from dashboard.static_files import SHARED_ROOT_FILES  # noqa: E402
from dashboard_preview_data import (  # noqa: E402
    DIAGNOSE_PROFILES,
    PREVIEW_WINTER_DEVICE_SERIES,
    _PREVIEW_BATTERY_STATES,
    _PREVIEW_BATTERY_VALUES,
    _PREVIEW_PACK_SERIES,
    build_scenario,
)
from forecast_preview_data import forecast_answers, forecast_series, forecast_status  # noqa: E402

DEFAULT_BUILD = ROOT / "build" / "dashboard-demo"

# The demo's instant: the day the documentation's screenshots show, at 12:30
# in Berlin, and after the scheduler's clock floor (ems/scheduler.py CLOCK_FLOOR), so the
# example schedules read as due rather than as a clock not yet set.
DEMO_NOW = datetime(2026, 10, 21, 10, 30, tzinfo=timezone.utc).timestamp()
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

SCENARIOS = ("normal", "ac-charging", "offline-device", "consumers")
DEFAULT_SCENARIO = "normal"

DEMO_AUTH = {
    "auth_configured": True,
    "authenticated": True,
    "csrf_token": "demo",
    "write_mode_available": True,
    "write_mode_active": True,
}

PLAIN_GETS = (
    "/api/ui-config",
    "/api/live",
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


def series_ids(scenario):
    """Every series id the dashboard can ask the history for in one scenario."""

    built = build_scenario(scenario, now=DEMO_NOW)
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

    def __enter__(self):
        self.server = preview.start_server(host="127.0.0.1", port=0, fixed_now=DEMO_NOW)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        for rule in EXAMPLE_RULES:
            self.post("/api/schedule/rules", {"rule": rule})
        return self

    def __exit__(self, *_exc):
        self.server.shutdown()
        self.server.server_close()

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


def scenario_data(server, scenario, forecast):
    """One scenario's answers, each with the path and the parameters it was asked with."""

    asked = [(path, {}) for path in PLAIN_GETS]
    asked += [("/api/diagnose", {"profile": profile}) for profile in DIAGNOSE_PROFILES]
    answers = [{"path": path, "params": params, "body": server.get(scenario, path, params)} for path, params in asked]
    answers += forecast
    for backup in server.get(scenario, "/api/maintenance/backups")["items"]:
        for path in READS_BY_FILE:
            body = server.post(path, {"file": backup["name"]}, scenario)
            answers.append({"path": path, "params": {"file": backup["name"]}, "body": body})
    everything = {"series": ",".join(series_ids(scenario))}
    return {
        "scenario": scenario,
        "now": instant(DEMO_NOW),
        "auth": {"signedIn": dict(DEMO_AUTH), "signedOut": server.get(SIGNED_OUT_SCENARIO, "/api/auth/status")},
        "answers": answers,
        "series": {
            "history": server.get(scenario, "/api/history/series", everything),
            "analytics": server.get(scenario, "/api/analytics/series", everything),
        },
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
    with Preview() as server:
        for scenario in SCENARIOS:
            write_json(data / f"{scenario}.json", scenario_data(server, scenario, forecast))
    write_json(data / "index.json", {"default": DEFAULT_SCENARIO, "scenarios": list(SCENARIOS), "now": instant(DEMO_NOW)})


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

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The dashboard demo the documentation website serves at ``dashboard-demo/``.

``scripts/build_dashboard_demo.py`` writes the local preview's answers out as
files and ``frontend/dashboard-demo/answers.js`` answers the dashboard's
requests from them. The two are paired here with the preview they copy: every
read the preview serves is written out or answered by name, and the forecast's
views and ranges are the dashboard's. The website's workflows build the demo
the way docs/developer/docs-site.md says. See frontend/dashboard-demo/tests/
for the answers themselves.
"""
import copy
import importlib.metadata
import importlib.util
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

pytestmark = [
    pytest.mark.integration,
    pytest.mark.documentation,
]

ROOT = Path(__file__).resolve().parents[1]
ANSWERS = ROOT / "frontend" / "dashboard-demo" / "answers.js"
PREVIEW = ROOT / "scripts" / "serve_dashboard_preview.py"
FORECAST_JS = ROOT / "frontend" / "dashboard-modern" / "src" / "lib" / "forecast.js"
WORKFLOWS = ROOT / ".github" / "workflows"

_spec = importlib.util.spec_from_file_location("build_dashboard_demo", ROOT / "scripts" / "build_dashboard_demo.py")
demo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(demo)
day = demo.day

# Reads of the preview the demo answers neither from a file nor by name, with the reason.
NOT_WRITTEN_OUT = {
    "/api/events": "the demo takes EventSource away, so the dashboard polls /api/live instead",
}


def _vite_output(root):
    root.mkdir(parents=True)
    (root / "index.html").write_text("<!doctype html><title>demo</title>", encoding="utf-8")
    (root / "fallback.js").write_text(f"(function () {{ if (!ok) {demo.FALLBACK_REDIRECT}; }})();", encoding="utf-8")
    (root / "unsupported.html").write_text(f"<link rel=stylesheet {demo.UNSUPPORTED_STYLES}>", encoding="utf-8")
    return root


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp("demo")
    return demo.build(root / "site" / "demo", _vite_output(root / "vite"))


def _file(built):
    return json.loads((built / demo.DATA_DIR / demo.DATA_FILE).read_text(encoding="utf-8"))


def _answers(built):
    return {(entry["path"], tuple(sorted(entry["params"].items()))): entry["body"] for entry in _file(built)["answers"]}


@pytest.fixture(scope="module")
def states():
    return day.simulate(datetime.fromtimestamp(demo.DEMO_NOW + demo.LIVE_MINUTES * 60, timezone.utc))


def test_the_day_holds_every_read_the_page_asks_for(built):
    answers = _answers(built)
    asked = {(path, ()) for path in demo.PLAIN_GETS} | {("/api/forecast", ())}
    asked |= {("/api/diagnose", (("profile", profile),)) for profile in demo.DIAGNOSE_PROFILES}
    asked |= {("/api/forecast/series", tuple(sorted(query.items()))) for query in demo.forecast_queries()}
    backups = [item["name"] for item in answers[("/api/maintenance/backups", ())]["items"]]
    asked |= {(path, (("file", name),)) for path in demo.READS_BY_FILE for name in backups}

    assert backups
    assert asked <= set(answers)
    series = _file(built)["series"]
    assert series["history"]["source"] == "sqlite"
    assert series["analytics"]["source"] == "influxdb"
    assert set(demo.series_ids(demo.day_story()[0])) == set(series["history"]["series"])


def test_the_demo_starts_signed_in_can_sign_out_and_carries_no_preview_token(built):
    auth = _file(built)["auth"]

    assert auth["signedIn"] == demo.DEMO_AUTH
    assert auth["signedIn"]["authenticated"] is True
    assert auth["signedOut"]["authenticated"] is False
    assert "preview-csrf-token" not in (built / demo.DATA_DIR / demo.DATA_FILE).read_text(encoding="utf-8")


def test_the_history_holds_every_series_the_preview_answers_for_the_battery_and_winter_views():
    """A list taken from the preview's own sets, not from series_ids: the winter
    view asks pv, ac_charge, battery, output and soc without a device as well."""

    ids = set(demo.series_ids(demo.day_story()[0]))

    assert set(demo.PREVIEW_WINTER_DEVICE_SERIES) <= ids
    assert set(demo._PREVIEW_BATTERY_STATES) | set(demo._PREVIEW_BATTERY_VALUES) <= ids
    assert set(demo.preview.PreviewHandler._SERIES_FIELDS) <= ids


def test_the_history_lines_are_the_days_not_the_previews_formulas(built):
    """The preview draws pv, battery, output and soc of its battery view by a
    formula; the demo draws every one of them, per device too, from the day."""

    history = _file(built)["series"]["history"]
    stories = demo.day_story()[2]
    lines = history["series"]

    assert len(history["time"]) == len(stories) == 24 * 3600 // demo.HISTORY_STEP + 1
    assert lines["pv"] == [state["pv"] for state in stories]
    assert lines["ac_charge@WR2"] == [state["devices"]["WR2"]["ac_charge"] for state in stories]
    assert lines["soc@WR1"] == [state["devices"]["WR1"]["soc"] for state in stories]


def test_the_live_frames_play_the_next_minutes_and_move(built):
    live = _file(built)["live"]
    values = {frame.get("pv_total_w", live["base"]["pv_total_w"]) for frame in live["frames"]}

    assert live["start"] == demo.instant(demo.DEMO_NOW)
    assert live["step_seconds"] == day.STEP
    assert len(live["frames"]) == demo.LIVE_MINUTES * 60 // day.STEP + 1
    assert live["frames"][0] == {}
    assert len(values) > 20


def test_the_day_shows_how_the_ems_steers(states):
    """What the demo is for: each battery charges and discharges, WR2 charges
    from WR1's PV once WR1 is full, the batteries rest at their reserve at
    night, and the grid meets what the EMS may not cover."""

    def at(hour, minute, date=21):
        moment = day.local(hour, minute, date)
        return min(states, key=lambda state: abs((state["time"] - moment).total_seconds()))

    for name in ("WR1", "WR2"):
        assert any(state["devices"][name]["battery"] > 100 for state in states), name
        assert any(state["devices"][name]["battery"] < -100 for state in states), name
    passing = [state for state in states if state["devices"]["WR2"]["ac_charge"] > 100]
    assert passing and all(state["devices"]["WR1"]["soc"] >= 99 for state in passing)
    assert at(3, 0)["resting"]
    assert at(14, 0)["devices"]["WR2"]["ac_charge"] > 100
    assert any(state["grid"] > 1000 for state in states)


def test_the_batteries_share_by_usable_energy_and_spare_the_reserve():
    assert day._share(600, {"WR1": 0.1, "WR2": 0.3}, {"WR1": 800, "WR2": 800}) == {"WR1": 150.0, "WR2": 450.0}
    assert day._share(600, {"WR1": 0.1, "WR2": 0.3}, {"WR1": 800, "WR2": 300}) == {"WR1": 300.0, "WR2": 300.0}
    assert day._share(600, {"WR1": 0.0, "WR2": 0.3}, {"WR1": 800, "WR2": 800}) == {"WR1": 0.0, "WR2": 600.0}
    assert day._care(day.MIN_SOC + 1, 0) == 0
    assert day._care(day.MIN_SOC + 1, 100) == 35
    assert day._care(day.MIN_SOC + 2, 0) == 50
    assert day._care(day.MIN_SOC + 3, 0) == day.DEVICE_MAX_W


def test_the_discharge_of_the_day_follows_the_usable_energy(states):
    both = [state for state in states if state["pv"] == 0 and all(day.MIN_SOC + 3 <= device["soc"] for device in state["devices"].values())
            and all(device["battery"] < -20 for device in state["devices"].values())]
    assert both
    for state in both:
        wr1, wr2 = state["devices"]["WR1"], state["devices"]["WR2"]
        usable = [day.CAPACITY_WH[name] * (state["devices"][name]["soc"] - day.MIN_SOC) for name in ("WR1", "WR2")]
        assert abs(wr1["battery"] / wr2["battery"] - usable[0] / usable[1]) < 0.1 * usable[0] / usable[1] + 0.05


def test_the_control_explanation_adds_up(built):
    data = _file(built)
    for frame in [data["live"]["base"], *(answers_merged(data["live"]["base"], frame) for frame in data["live"]["frames"])]:
        explain = frame["control_explain"]
        shares = sum(max(0, device["allocated_target_w"]) for device in frame["devices"].values())
        assert explain["allocated_target_total_w"] == explain["commanded_total_w"]
        assert abs(explain["allocated_target_total_w"] - shares) <= 1
        assert explain["allocated_target_total_w"] <= explain["requested_total_w"] + 1
        for device in frame["devices"].values():
            if device["ac_mode"] == 1:
                assert device["allocated_target_w"] == -device["ac_charge_w"] or device["ac_charge_w"] == 0


def answers_merged(base, frame):
    merged = copy.deepcopy(base)
    stack = [(merged, frame)]
    while stack:
        target, change = stack.pop()
        for key, value in change.items():
            if isinstance(value, dict) and isinstance(target.get(key), dict):
                stack.append((target[key], value))
            else:
                target[key] = value
    return merged


def test_the_signed_out_session_is_the_previews_read_only_one(built):
    signed_out = _file(built)["auth"]["signedOut"]
    assert signed_out == demo.preview_data.build_scenario(demo.SIGNED_OUT_SCENARIO, now=demo.DEMO_NOW)["auth"]
    assert signed_out["auth_configured"] is True
    assert signed_out != _file(built)["auth"]["signedIn"]


def test_the_longer_periods_hold_today_and_yesterday(built):
    stats = _file(built)["live"]["base"]["energy_stats"]
    for period in ("last_7_days", "last_4_weeks", "last_12_months", "lifetime"):
        for channel, value in stats[period]["channels"].items():
            assert value["kwh"] >= stats["today"]["channels"][channel]["kwh"] + stats["yesterday"]["channels"][channel]["kwh"] - 0.01, (period, channel)


def test_the_preview_is_restored_when_its_start_fails(monkeypatch):
    original = demo.preview.build_scenario

    def refuse(**_kwargs):
        raise OSError("no port")

    monkeypatch.setattr(demo.preview, "start_server", refuse)
    with pytest.raises(OSError):
        with demo.Preview({}):
            pass
    assert demo.preview.build_scenario is original


def test_the_day_keeps_the_limits_and_the_balance(states):
    for state in states:
        outputs = [device["output"] for device in state["devices"].values()]
        assert max(outputs) <= day.DEVICE_MAX_W + 0.5
        assert sum(outputs) <= day.MAX_TOTAL_W + 0.5
        assert all(day.MIN_SOC <= device["soc"] <= day.MAX_SOC for device in state["devices"].values())
        balance = state["load"] - sum(outputs) + sum(device["ac_charge"] for device in state["devices"].values())
        assert abs(state["grid"] - balance) <= 6.5


def test_the_periods_of_today_and_yesterday_are_the_days(built):
    stats = _file(built)["live"]["base"]["energy_stats"]
    today = [state for state in day.simulate(datetime.fromtimestamp(demo.DEMO_NOW, timezone.utc)) if state["time"] >= day.local(0, 0)]
    sums = day.totals(today)

    assert stats["today"]["channels"]["pv_yield"]["wh"] == round(sums["pv"], 1)
    assert stats["today"]["inverter_output_wh"] == round(sums["output"], 1)
    assert stats["yesterday"]["channels"]["home_consumption"]["wh"] > 0


def test_the_example_schedules_are_due_on_a_clock_the_scheduler_trusts(built):
    from ems.scheduler import CLOCK_FLOOR

    schedule = _answers(built)[("/api/schedule", ())]

    assert datetime.fromtimestamp(demo.DEMO_NOW, timezone.utc) >= CLOCK_FLOOR
    assert schedule["clock_trusted"] is True
    assert sorted(rule["name"] for rule in schedule["rules"]) == sorted(rule["name"] for rule in demo.EXAMPLE_RULES)


def test_the_forecast_is_answered_on_the_demos_instant(built):
    status = _answers(built)[("/api/forecast", ())]
    snapshot_days = status["status"]["snapshot"]["days"]

    assert snapshot_days[0]["start"] <= demo.DEMO_NOW < snapshot_days[0]["end"]


def test_an_old_browser_is_sent_to_the_demos_own_page_and_its_styles(built):
    text = (built / "fallback.js").read_text(encoding="utf-8")
    page = (built / "unsupported.html").read_text(encoding="utf-8")

    assert 'window.location.replace("./unsupported.html")' in text
    assert '"/unsupported.html"' not in text
    assert 'href="./unsupported.css"' in page


def test_the_shared_page_for_an_old_browser_still_names_what_the_demo_rewrites():
    shared = ROOT / "frontend" / "shared" / "unsupported"

    assert (shared / "fallback.js").read_text(encoding="utf-8").count(demo.FALLBACK_REDIRECT) == 1
    assert (shared / "unsupported.html").read_text(encoding="utf-8").count(demo.UNSUPPORTED_STYLES) == 1


def test_the_vendored_chart_is_beside_the_page(built):
    for name in demo.SHARED_ROOT_FILES:
        assert (built / name).read_bytes() == (demo.STATIC_DIR / name).read_bytes()


def test_a_build_that_fails_part_way_leaves_no_destination_behind(tmp_path):
    vite = _vite_output(tmp_path / "vite")
    (vite / "unsupported.html").write_text("<link rel=stylesheet href=elsewhere.css>", encoding="utf-8")

    with pytest.raises(SystemExit, match="unsupported.html no longer names"):
        demo.build(tmp_path / "demo", vite)
    assert not (tmp_path / "demo").exists()


def test_a_destination_that_exists_and_a_missing_build_are_refused(tmp_path):
    vite = _vite_output(tmp_path / "vite")
    (tmp_path / "taken").mkdir()

    with pytest.raises(SystemExit, match="exists already"):
        demo.build(tmp_path / "taken", vite)
    with pytest.raises(SystemExit, match="npm run build:dashboard-demo"):
        demo.build(tmp_path / "new", tmp_path / "nothing")


def _preview_reads():
    body = PREVIEW.read_text(encoding="utf-8").split("    def do_GET(self):", 1)[1].split("    def do_POST(self):", 1)[0]
    return set(re.findall(r'path (?:==|\.startswith\()\s*"(/api/[^"]*)"', body))


def _named_in_answers():
    return set(re.findall(r'"(/api/[a-z/-]+)"', ANSWERS.read_text(encoding="utf-8")))


def _preview_writes():
    body = PREVIEW.read_text(encoding="utf-8").split("    def _handle_write(self):", 1)[1].split("\n    def ", 1)[0]
    return set(re.findall(r'path (?:==|in \()\s*"(/api/[^"]*)"', body)) | set(re.findall(r'"(/api/[a-z/-]+)"\)', body))


def test_every_post_the_demo_answers_as_a_read_is_one_the_preview_serves():
    """The schedule preview, a backup's details, its restore plan and the session
    are POSTs that read; the demo answers them by name, so a renamed route would
    fall through to the refusal of a change without a test noticing."""

    by_name = {"/api/schedule/preview", "/api/auth/login", "/api/auth/logout", "/api/auth/refresh", *demo.READS_BY_FILE}
    writes = _preview_writes()

    assert by_name <= _named_in_answers()
    assert set(demo.READS_BY_FILE) | {"/api/auth/login", "/api/auth/logout", "/api/auth/refresh"} <= writes


def test_every_read_the_preview_serves_is_written_out_or_answered_by_name():
    reads = _preview_reads()
    handled = set(demo.PLAIN_GETS) | {"/api/auth/status", "/api/diagnose", "/api/forecast"} | _named_in_answers()
    handled |= {f"{path}/" for path in handled}

    assert len(reads) >= 15
    assert sorted(reads - handled - set(NOT_WRITTEN_OUT)) == []


def test_every_named_exception_is_a_read_of_the_preview():
    assert set(NOT_WRITTEN_OUT) <= _preview_reads()


def _js_list(name):
    match = re.search(rf"export const {name} = Object\.freeze\(\[([^\]]*)\]\)", FORECAST_JS.read_text(encoding="utf-8"))
    return tuple(re.findall(r'"([^"]+)"', match.group(1)))


def test_the_forecast_ranges_are_the_dashboards():
    assert demo.WEATHER_RANGES == _js_list("WEATHER_RANGES")
    assert demo.ACCURACY_RANGES == _js_list("ACCURACY_RANGES")
    assert demo.EFFICIENCY_RANGES == _js_list("EFFICIENCY_RANGES")


def test_the_forecast_views_the_page_answers_are_the_ones_written_out():
    block = ANSWERS.read_text(encoding="utf-8").split("const FORECAST_PARAMS = Object.freeze({", 1)[1].split("});", 1)[0]
    answered = set(re.findall(r"^\s+([a-z]+):", block, flags=re.MULTILINE))

    assert answered == {query["view"] for query in demo.forecast_queries()}


def test_the_demo_is_served_where_the_website_puts_it():
    assert demo.site_path() == f"/ems-solarflow-api-control/{demo.SITE_DIR}/"


def test_the_demos_directory_is_none_the_documentation_already_has():
    """Zensical copies every file of docs/ into the site before the demo is
    written beside it, and the demo refuses a directory that exists: docs/demo/,
    the install animation, made the first website build on the branch fail."""

    assert not (ROOT / "docs" / demo.SITE_DIR).exists()


_LOADED = """
import importlib.metadata, pathlib, sys, sysconfig, tempfile
before = set(sys.modules)
sys.path[:0] = ["scripts", "."]
import build_dashboard_demo as demo
with tempfile.TemporaryDirectory() as root:
    vite = pathlib.Path(root) / "vite"
    vite.mkdir()
    (vite / "index.html").write_text("<!doctype html>")
    (vite / "fallback.js").write_text(demo.FALLBACK_REDIRECT)
    (vite / "unsupported.html").write_text(demo.UNSUPPORTED_STYLES)
    demo.build(pathlib.Path(root) / "demo", vite)
roots = {sysconfig.get_paths()[key] for key in ("purelib", "platlib")}
owners = importlib.metadata.packages_distributions()
loaded = set()
for name, module in list(sys.modules.items()):
    path = getattr(module, "__file__", None) or ""
    if name not in before and "." not in name and any(path.startswith(root) for root in roots):
        loaded.update(owners.get(name, [name]))
print("\\n".join(sorted(loaded)))
"""


def _name(requirement):
    return re.split(r"[\s;<>=!~\[]", requirement.strip(), maxsplit=1)[0].lower().replace("_", "-")


def _installed_by(*files):
    """The distributions the requirement files install, with what they pull in."""

    wanted = [_name(line) for path in files for line in (ROOT / path).read_text(encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")]
    found = set()
    while wanted:
        name = wanted.pop()
        if name in found:
            continue
        found.add(name)
        try:
            requires = importlib.metadata.requires(name) or []
        except importlib.metadata.PackageNotFoundError:
            continue
        wanted += [_name(entry) for entry in requires if "extra ==" not in entry]
    return found


def test_the_website_installs_every_package_the_demos_build_imports():
    """The website's build installs requirements-docs.txt and requirements.txt
    and nothing else, and the demo's build reaches the EMS through the preview:
    a package it imports that neither file brings would fail every docs build
    while every test, run with the whole development environment, passed. The
    whole build runs, so a package the preview imports only when it answers
    counts too; what the interpreter loaded before it (a site hook such as
    setuptools' distutils shim) does not."""

    run = subprocess.run([sys.executable, "-I", "-c", _LOADED], cwd=ROOT, capture_output=True, text=True, check=True, timeout=300)
    loaded = {_name(line) for line in run.stdout.split() if line}

    assert loaded
    assert sorted(loaded - _installed_by("requirements-docs.txt", "requirements.txt")) == []


def _steps(path):
    return [step.get("run", "") for step in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]["build"]["steps"]]


@pytest.mark.parametrize("workflow", ["docs-site.yml", "docs-site-publish.yml"])
def test_the_website_builds_the_demo_between_the_site_and_its_link_check(workflow):
    steps = _steps(WORKFLOWS / workflow)
    order = [
        next(index for index, run in enumerate(steps) if run.startswith(command))
        for command in (
            "zensical build",
            "npm ci",
            "npm run build:dashboard-demo",
            f"python3 scripts/build_dashboard_demo.py build/docs-site/{demo.SITE_DIR}",
            "python3 scripts/docs_site.py check",
        )
    ]

    assert order == sorted(order)

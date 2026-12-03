# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The time zone the EMS keeps its hours in: the setting, else the host's, else the environment."""

import pytest

from ems import time_zone

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("value", "name"),
    [
        ("Europe/Berlin", "Europe/Berlin"),
        (" America/Argentina/Buenos_Aires ", "America/Argentina/Buenos_Aires"),
        ("UTC", "UTC"),
        ("Etc/GMT-1", "Etc/GMT-1"),
        ("", None),
        (None, None),
        ("Mars/Olympus", None),
        ("/etc/localtime", None),
        ("../../etc/passwd", None),
        ("CET-1CEST,M3.5.0,M10.5.0/3", None),
        (5, None),
    ],
)
def test_a_zone_is_a_name_the_zone_database_knows(value, name):
    assert time_zone.zone_name(value) == name


def test_the_setting_wins_over_the_hosts_zone(tmp_path):
    (tmp_path / time_zone.HOST_ZONE_FILENAME).write_text("Europe/Berlin\n")

    assert time_zone.chosen_zone({"system": {"timezone": "Asia/Bangkok"}}, tmp_path) == ("Asia/Bangkok", "setting")
    assert time_zone.chosen_zone({"system": {"timezone": ""}}, tmp_path) == ("Europe/Berlin", "host")
    assert time_zone.chosen_zone({"system": {"timezone": "Nowhere/Land"}}, tmp_path) == ("Europe/Berlin", "host")


def test_without_a_setting_or_a_host_zone_the_environment_stays(tmp_path):
    (tmp_path / time_zone.HOST_ZONE_FILENAME).write_text("not a zone")

    assert time_zone.chosen_zone({}, tmp_path) == (None, "environment")
    assert time_zone.chosen_zone({"system": {}}, tmp_path / "missing") == (None, "environment")


@pytest.mark.parametrize(
    ("timezone_file", "link", "name"),
    [
        ("Europe/Berlin\n", "/usr/share/zoneinfo/Europe/Paris", "Europe/Berlin"),
        ("", "/usr/share/zoneinfo/Europe/Paris", "Europe/Paris"),
        (None, "../usr/share/zoneinfo/America/New_York", "America/New_York"),
        ("garbage", "/etc/localtime-elsewhere", None),
        (None, None, None),
    ],
)
def test_the_hosts_zone_is_read_from_its_timezone_file_else_its_localtime_link(timezone_file, link, name):
    assert time_zone.host_zone_from(timezone_file, link) == name


def test_applying_a_zone_sets_tz_and_tells_the_c_library():
    environ = {}
    calls = []

    time_zone.apply_zone("Europe/Berlin", environ, tzset=lambda: calls.append(environ.get("TZ")))

    assert environ == {"TZ": "Europe/Berlin"}
    assert calls == ["Europe/Berlin"]


def test_the_running_zone_says_where_it_came_from_and_what_the_next_start_takes(tmp_path):
    config = {"system": {"timezone": "Europe/Berlin"}}
    missing = str(tmp_path / "no-localtime")

    assert time_zone.running_zone(config, tmp_path, {"TZ": "Europe/Berlin"}, missing) == {"zone": "Europe/Berlin", "source": "setting", "next_start": None}
    assert time_zone.running_zone(config, tmp_path, {}, missing) == {"zone": "UTC", "source": "environment", "next_start": "Europe/Berlin"}
    assert time_zone.running_zone({}, tmp_path, {"TZ": "Asia/Bangkok"}, missing) == {"zone": "Asia/Bangkok", "source": "environment", "next_start": None}

    (tmp_path / time_zone.HOST_ZONE_FILENAME).write_text("Europe/Paris\n")
    assert time_zone.running_zone({}, tmp_path, {"TZ": "Europe/Paris"}, missing)["source"] == "host"


def test_without_tz_the_process_zone_is_where_localtime_links(tmp_path):
    link = tmp_path / "localtime"
    link.symlink_to("/usr/share/zoneinfo/Europe/Berlin")

    assert time_zone.process_zone_name({}, str(link)) == "Europe/Berlin"
    assert time_zone.process_zone_name({"TZ": ":America/New_York"}, str(link)) == "America/New_York"
    assert time_zone.process_zone_name({"TZ": "garbage-zone"}, str(tmp_path / "none")) == "UTC"


@pytest.mark.parametrize(("value", "name"), [("Asia/Calcutta", "Asia/Kolkata"), ("Europe/Kiev", "Europe/Kyiv"), ("localtime", None), ("Factory", None), ("posixrules", None), ("europe/berlin", None)])
def test_an_older_browser_name_reads_as_todays_and_entries_that_name_no_place_are_refused(value, name):
    assert time_zone.zone_name(value) == name


def test_every_older_name_leads_to_a_zone_the_database_keeps():
    assert {old: time_zone.zone_name(new) for old, new in time_zone.LEGACY_NAMES.items()} == time_zone.LEGACY_NAMES


def test_the_host_file_is_read_only_as_a_small_regular_file(tmp_path):
    import os

    target = tmp_path / "elsewhere"
    target.write_text("Europe/Berlin\n")
    path = tmp_path / time_zone.HOST_ZONE_FILENAME
    path.symlink_to(target)
    assert time_zone.read_host_zone(tmp_path) is None

    path.unlink()
    os.mkfifo(path)
    assert time_zone.read_host_zone(tmp_path) is None

    path.unlink()
    path.write_text("Europe/Berlin" + " " * time_zone.LONGEST_HOST_FILE)
    assert time_zone.read_host_zone(tmp_path) is None

    path.write_text("Europe/Berlin\n")
    assert time_zone.read_host_zone(tmp_path) == "Europe/Berlin"


def test_the_config_is_read_fresh_and_an_unreadable_one_names_no_zone(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"system": {"timezone": "Europe/Berlin"}}')

    assert time_zone.configured_zone(time_zone.read_config(path)) == "Europe/Berlin"
    path.write_text("{not json")
    assert time_zone.read_config(path) == {}
    assert time_zone.read_config(tmp_path / "missing.json") == {}


def test_the_dashboard_reads_the_zone_setting_from_the_file_so_a_changed_one_shows_as_waiting():
    import ast
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "ems-solarflow-api-control.py").read_text(encoding="utf-8")
    call = next(
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.keyword) and node.arg == "time_zone_status"
    )

    assert "time_zone.read_config(cfg.config_path())" in ast.unparse(call.value)


def test_the_ems_sets_its_zone_before_it_reads_the_config_and_names_a_zone_it_cannot_use():
    import ast
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "ems-solarflow-api-control.py").read_text(encoding="utf-8")
    main = next(node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name == "main")
    first = {}
    for node in ast.walk(main):
        if isinstance(node, ast.Call):
            first[ast.unparse(node.func)] = min(node.lineno, first.get(ast.unparse(node.func), node.lineno))

    assert first["time_zone.apply_zone"] < first["cfg.initialize"]
    assert "time_zone_invalid" in ast.unparse(main)


def test_an_older_name_in_tz_that_the_database_lacks_runs_on_utc(monkeypatch, tmp_path):
    monkeypatch.setattr(time_zone, "known_zones", lambda: frozenset({"Asia/Kolkata", "Europe/Berlin"}))

    assert time_zone.process_zone_name({"TZ": "Asia/Calcutta"}, str(tmp_path / "none")) == "UTC"
    assert time_zone.process_zone_name({"TZ": "Asia/Kolkata"}, str(tmp_path / "none")) == "Asia/Kolkata"


def test_a_zone_is_reported_by_its_key_and_no_zone_as_none():
    from datetime import timezone
    from zoneinfo import ZoneInfo

    assert time_zone.zone_key(ZoneInfo("Europe/Berlin")) == "Europe/Berlin"
    assert time_zone.zone_key(timezone.utc) == "UTC"
    assert time_zone.zone_key(None) is None


def test_the_ems_applies_the_zone_once_more_when_the_loaded_config_names_another():
    import ast
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "ems-solarflow-api-control.py").read_text(encoding="utf-8")
    main = next(node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name == "main")
    calls = [(node.lineno, ast.unparse(node)) for node in ast.walk(main) if isinstance(node, ast.Call)]
    initialize = min(line for line, text in calls if text.startswith("cfg.initialize("))

    after = [text for line, text in calls if line > initialize and text.startswith("time_zone.")]
    assert "time_zone.chosen_zone(cfg.CONFIG, data_dir)" in after
    assert "time_zone.apply_zone(loaded_zone)" in after
    assert "time_zone.zone_key(schedule_zone)" in after


def test_the_utc_names_are_the_dashboards():
    from pathlib import Path

    from tests.modern_frontend import js_export

    names = js_export(Path(__file__).resolve().parents[1] / "frontend" / "dashboard-modern" / "src" / "lib" / "timeZone.js", "UTC_NAMES")
    if names is None:
        pytest.skip("Node is required")
    assert set(names) == time_zone.UTC_NAMES

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Where every write target goes, as the EMS answers it, and the frost trace's place as a storage setting."""

import json
from types import SimpleNamespace

import pytest

from ems import config as cfg
from ems import diagnostics, frost_recorder, storage

pytestmark = pytest.mark.unit


def _mountinfo(tmp_path, *mounts):
    lines = [
        f"{index} 1 0:{index} / {point} rw,relatime shared:{index} - {fstype} {fstype} rw"
        for index, (point, fstype) in enumerate(mounts, start=20)
    ]
    path = tmp_path / "mountinfo"
    path.write_text("\n".join(lines) + "\n")
    return str(path)


@pytest.mark.parametrize(
    ("named", "earlier", "chosen"),
    [
        (None, None, "ram"),
        ("disk", "path", "disk"),
        ("usb", "disk", "ram"),
        (None, "path", "path"),
        (None, "usb", "ram"),
    ],
    ids=["default", "storage_wins", "unreadable_storage", "earlier_build", "unreadable_earlier"],
)
def test_the_storage_setting_places_the_trace_else_an_earlier_builds_choice_else_ram(named, earlier, chosen):
    assert frost_recorder.chosen_location(named, earlier) == chosen


def test_the_place_an_earlier_build_kept_under_diagnostics_moves_into_storage_and_one_storage_names_stays():
    moved, changes = storage.rewrite_storage_keys({"diagnostics": {"frost_recorder": True, "frost_recorder_location": " disk "}})
    kept, kept_changes = storage.rewrite_storage_keys({
        "diagnostics": {"frost_recorder_location": "disk"},
        "storage": {"frost_trace_location": "path"},
    })

    assert moved == {"diagnostics": {"frost_recorder": True}, "storage": {"frost_trace_location": "disk"}}
    assert changes == ['diagnostics.frost_recorder_location -> storage.frost_trace_location ("disk")']
    assert kept == {"diagnostics": {}, "storage": {"frost_trace_location": "path"}}
    assert kept_changes == ["diagnostics.frost_recorder_location removed; storage.frost_trace_location kept"]


def test_the_running_ems_places_the_trace_where_storage_says_and_else_where_an_earlier_build_said(monkeypatch, tmp_path):
    monkeypatch.setattr(cfg, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(cfg, "RUNTIME_STATE_PATH", str(tmp_path / "data" / "runtime-state.json"))
    earlier = SimpleNamespace(data={"diagnostics": {"frost_recorder": True, "frost_recorder_location": "disk"}})

    monkeypatch.setattr(cfg, "CONFIG", {})
    assert cfg.frost_trace_location(earlier) == "disk"
    assert cfg.frost_placement(earlier).path == tmp_path / "data" / "diagnostics" / "frost-trace.jsonl"
    assert cfg.frost_trace_location(SimpleNamespace(data={})) == "ram"

    monkeypatch.setattr(cfg, "CONFIG", {"storage": {"frost_trace_location": "path", "frost_trace_dir": "usb"}})
    assert cfg.frost_trace_location(earlier) == "path"
    assert cfg.frost_placement(earlier).path == tmp_path / "usb" / "frost-trace.jsonl"


def test_a_target_s_size_is_its_files_a_database_s_journals_and_a_directory_s_listed_files(tmp_path):
    database = tmp_path / "history.sqlite"
    database.write_bytes(b"x" * 100)
    (tmp_path / "history.sqlite-wal").write_bytes(b"x" * 40)
    live = tmp_path / "live"
    live.mkdir()
    (live / "control-status.json").write_bytes(b"x" * 7)
    (live / "unrelated.txt").write_bytes(b"x" * 1000)

    assert storage.target_bytes(storage.TARGET["history_database_path"], database) == 140
    assert storage.target_bytes(storage.TARGET["live_dir"], live) == 7
    assert storage.target_bytes(storage.TARGET["state_database_path"], tmp_path / "missing.sqlite") == 0
    state = tmp_path / "state"
    state.mkdir()
    (state / "rt.json").write_bytes(b"x" * 100)
    (state / "rt.json.last-good").write_bytes(b"x" * 100)
    (state / "runtime-state.json.last-good").write_bytes(b"x" * 1000)
    (state / "schedules.json").write_bytes(b"x" * 10)
    assert storage.target_bytes(storage.TARGET["runtime_state_path"], state / "rt.json") == 210
    assert storage.DIRECTORY_TARGETS <= set(storage.TARGET)


def test_the_overview_names_every_target_where_it_goes_whether_that_is_ram_and_its_size(tmp_path, monkeypatch):
    monkeypatch.setattr(frost_recorder, "RAM_ROOT", str(tmp_path / "shm"))
    (tmp_path / "shm").mkdir()
    monkeypatch.setattr(diagnostics, "BASE_DIR", str(tmp_path))
    runtime = tmp_path / "data" / "runtime-state.json"
    runtime.parent.mkdir()
    runtime.write_text(json.dumps({"diagnostics": {"frost_recorder": True}}), encoding="utf-8")
    (tmp_path / "data" / "diagnostics").mkdir()
    (tmp_path / "data" / "diagnostics" / "frost-trace.jsonl").write_text('{"at":1}\n', encoding="utf-8")
    mountinfo = _mountinfo(tmp_path, ("/", "ext4"), (str(tmp_path / "shm"), "tmpfs"))
    config = {"dashboard": {"enabled": False}, "diagnostics": {"frost_recorder_location": "disk"}}

    disk = diagnostics.storage_overview(config, str(runtime), mountinfo)["targets"]
    ram = diagnostics.storage_overview({"dashboard": {"enabled": False}}, str(runtime), mountinfo)["targets"]

    assert [entry["key"] for entry in disk] == [target.key for target in storage.TARGETS]
    by_key = {entry["key"]: entry for entry in disk}
    assert by_key["runtime_state_path"]["written"] is True and by_key["runtime_state_path"]["ram"] is False
    assert by_key["runtime_state_path"]["bytes"] == runtime.stat().st_size
    assert by_key["history_database_path"]["written"] is False
    frost = by_key["frost_trace_dir"]
    assert (frost["location"], frost["recorder"], frost["kept"], frost["ram"]) == ("disk", True, None, False)
    assert frost["path"] == str(tmp_path / "data" / "diagnostics") and frost["bytes"] == 9
    frost = {entry["key"]: entry for entry in ram}["frost_trace_dir"]
    assert (frost["location"], frost["ram"], frost["filesystem"]) == ("ram", True, "tmpfs")
    assert frost["path"] == str(frost_recorder.ram_dir(runtime)) and frost["kept"] == str(tmp_path / "data" / "diagnostics")


def test_the_app_knows_the_words_for_every_write_target_and_each_feature_line_names_one_of_a_real_section():
    import re
    from pathlib import Path

    from ems.config_catalog import get_config_feature_sections

    source = (Path(__file__).resolve().parents[1] / "frontend" / "shared" / "lib" / "storage.svelte.js").read_text(encoding="utf-8")
    listed = re.findall(r'"([a-z_]+)"', re.search(r"STORAGE_TARGETS = Object\.freeze\(\[(.*?)\]\)", source).group(1))
    features = dict(re.findall(r'^\s+([a-z_]+): "([a-z_]+)",$', re.search(r"FEATURE_TARGETS = Object\.freeze\(\{(.*?)\}\)", source, re.S).group(1), re.M))
    sections = {section["id"] for section in get_config_feature_sections()}

    assert listed == [target.key for target in storage.TARGETS]
    assert features and set(features.values()) <= set(listed)
    assert set(features) <= sections


def test_every_storage_setting_sits_in_the_card_of_its_target_and_every_target_in_one_group():
    import re
    from pathlib import Path

    from ems.config_catalog import get_config_feature_sections

    source = (Path(__file__).resolve().parents[1] / "frontend" / "shared" / "lib" / "storage.svelte.js").read_text(encoding="utf-8")
    groups = {
        group: re.findall(r'"([a-z_]+)"', targets)
        for group, targets in re.findall(r'id: "([a-z]+)", targets: Object\.freeze\(\[(.*?)\]\)', source)
    }
    settings = dict(re.findall(r'^\s+([a-z_]+): "(storage\.[a-z_]+)",$', re.search(r"TARGET_SETTINGS = Object\.freeze\(\{(.*?)\}\)", source, re.S).group(1), re.M))
    place = re.search(r'FROST_PLACE_SETTING = "([^"]+)"', source).group(1)
    every = next(section for section in get_config_feature_sections() if section["id"] == "storage")["fields"]
    editable = {field["path"] for field in next(section for section in get_config_feature_sections(mode="maintenance") if section["id"] == "storage")["fields"]}
    grouped = [key for targets in groups.values() for key in targets]

    assert sorted(grouped) == sorted(target.key for target in storage.TARGETS) and len(grouped) == len(set(grouped))
    assert set(settings) == set(grouped)
    assert {field["path"] for field in every} == set(settings.values()) | {place}
    assert place in editable and settings["frost_trace_dir"] in editable
    assert not {settings[key] for key in groups["keep"]} & editable


def test_the_dashboard_links_to_the_address_the_admin_gives_the_storage_section():
    import re
    from pathlib import Path

    from ems.config_catalog import get_config_feature_sections

    source = (Path(__file__).resolve().parents[1] / "frontend" / "shared" / "lib" / "storage.svelte.js").read_text(encoding="utf-8")
    address = re.search(r'STORAGE_SETTINGS_ADDRESS = "([^"]+)"', source).group(1)
    section = next(section for section in get_config_feature_sections() if section["id"] == "storage")

    assert address == f"{'expert' if section['setup_group'] == 'advanced' else 'features'}/storage"


def test_emsctl_get_names_the_place_an_earlier_build_left_in_the_runtime_state_and_the_upgrade_moves_the_config_key_once():
    from ems import settings_cli

    earlier = {"diagnostics": {"frost_recorder": True, "frost_recorder_location": "disk"}}

    held = settings_cli.describe("storage.frost_trace_location", earlier, {})
    named = settings_cli.describe("storage.frost_trace_location", earlier, {"storage": {"frost_trace_location": "ram"}})
    unreadable = settings_cli.describe("storage.frost_trace_location", {"diagnostics": {"frost_recorder_location": "usb"}}, {})

    assert (held["value"], held["held_under"], held["held_in_runtime"]) == ("disk", "diagnostics.frost_recorder_location", True)
    assert named["value"] == "ram" and "held_under" not in named
    assert unreadable["shown"] == "(not set)" and "held_under" not in unreadable
    for empty in ("", None):
        named_empty = settings_cli.describe("storage.frost_trace_location", earlier, {"storage": {"frost_trace_location": empty}})
        assert (named_empty["value"], named_empty["held_in_runtime"]) == ("disk", True)
    spaced = settings_cli.describe("storage.frost_trace_location", {"diagnostics": {"frost_recorder_location": " disk "}}, {})
    assert "held_under" not in spaced and frost_recorder.chosen_location(None, " disk ") == "ram"

    plan = cfg.build_config_upgrade_plan({"diagnostics": {"frost_recorder_location": "disk"}}, None)
    assert "storage.frost_trace_location" not in [item["path"] for item in plan["add"]]
    assert [item["value"] for item in plan["migrate"] if item["path"] == "storage"] == [
        'diagnostics.frost_recorder_location -> storage.frost_trace_location ("disk")'
    ]
    assert plan["upgraded_config"]["storage"]["frost_trace_location"] == "disk"

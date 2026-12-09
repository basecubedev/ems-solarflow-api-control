# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Where the EMS writes: one path per write target in the ``storage`` section (docs/technical/storage.md).

The live files may live in RAM; the runtime state, the dashboard history and
the EMS state database must survive a reboot. A config that still names a
path where an older release kept it is read as if it named it in
``storage``, and the config upgrade moves it there without ever trading a
path the operator chose for the default.
"""

import json
import re
from pathlib import Path

import pytest

from ems import config as cfg
from ems import paths
from ems import storage

pytestmark = [pytest.mark.unit, pytest.mark.config]

LEGACY = {
    "system": {"runtime_state_path": "state/rt.json"},
    "dashboard": {"database_path": "/mnt/usb/history.sqlite"},
    "battery_full_charge_assist": {"state_database_path": "state/ems_state.sqlite"},
}


def test_every_target_has_a_kind_and_says_what_a_reboot_in_ram_loses():
    assert [target.key for target in storage.TARGETS] == [
        "live_dir",
        "runtime_state_path",
        "history_database_path",
        "state_database_path",
        "frost_trace_dir",
    ]
    assert {target.kind for target in storage.TARGETS} == {storage.LIVE, storage.HISTORY, storage.STATE, storage.TRACE}
    assert all(target.loss for target in storage.TARGETS)
    assert set(cfg.STORAGE_DEFAULTS) == {
        target.key for target in storage.TARGETS if target.kind not in (storage.LIVE, storage.TRACE)
    }


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        ({}, {
            "live_dir": None, "runtime_state_path": None, "history_database_path": None, "state_database_path": None,
            "frost_trace_dir": None,
        }),
        (LEGACY, {
            "live_dir": None,
            "runtime_state_path": "state/rt.json",
            "history_database_path": "/mnt/usb/history.sqlite",
            "state_database_path": "state/ems_state.sqlite",
            "frost_trace_dir": None,
        }),
        ({**LEGACY, "storage": {"history_database_path": "/mnt/ssd/h.sqlite", "live_dir": "/run/ems", "frost_trace_dir": "/mnt/usb/frost"}}, {
            "live_dir": "/run/ems",
            "runtime_state_path": "state/rt.json",
            "history_database_path": "/mnt/ssd/h.sqlite",
            "state_database_path": "state/ems_state.sqlite",
            "frost_trace_dir": "/mnt/usb/frost",
        }),
        ({"storage": {"live_dir": "  ", "runtime_state_path": None, "frost_trace_dir": " "}}, {
            "live_dir": None, "runtime_state_path": None, "history_database_path": None, "state_database_path": None,
            "frost_trace_dir": None,
        }),
    ],
)
def test_a_path_is_the_storage_entry_else_the_older_key_else_none(config, expected):
    assert {target.key: storage.configured(config, target.key) for target in storage.TARGETS} == expected


def test_a_path_nobody_names_runs_its_default():
    assert storage.path_setting({}, "history_database_path") == "data/ems_dashboard.sqlite"
    assert storage.path_setting({}, "state_database_path") == "data/ems_state.sqlite"
    assert storage.path_setting({}, "live_dir") is None


def test_the_older_keys_move_into_storage_and_a_path_storage_names_stays():
    config = {**json.loads(json.dumps(LEGACY)), "storage": {"state_database_path": "kept.sqlite"}}
    config["dashboard"]["enabled"] = True

    rewritten, changes = storage.rewrite_storage_keys(config)

    assert rewritten["storage"] == {
        "state_database_path": "kept.sqlite",
        "runtime_state_path": "state/rt.json",
        "history_database_path": "/mnt/usb/history.sqlite",
    }
    assert rewritten["system"] == {}
    assert rewritten["dashboard"] == {"enabled": True}
    assert rewritten["battery_full_charge_assist"] == {}
    assert changes == [
        'system.runtime_state_path -> storage.runtime_state_path ("state/rt.json")',
        'dashboard.database_path -> storage.history_database_path ("/mnt/usb/history.sqlite")',
        "battery_full_charge_assist.state_database_path removed; storage.state_database_path kept",
    ]
    assert config["system"] == {"runtime_state_path": "state/rt.json"}


def test_a_config_without_older_keys_is_not_rewritten():
    config = {"system": {"enabled": True}, "storage": {"live_dir": "/run/ems"}}

    assert storage.rewrite_storage_keys(config) == (config, [])
    assert cfg.rewrite_retired_config_shapes(config) == (config, [])


def test_an_empty_older_key_goes_without_naming_a_path():
    rewritten, changes = storage.rewrite_storage_keys({"system": {"runtime_state_path": ""}})

    assert rewritten == {"system": {}, "storage": {}}
    assert changes == ["system.runtime_state_path removed"]


def test_every_reader_of_a_loaded_config_runs_the_moved_path():
    loaded = cfg.apply_runtime_config_defaults(json.loads(json.dumps(LEGACY)))

    assert loaded["storage"]["runtime_state_path"] == "state/rt.json"
    assert loaded["storage"]["history_database_path"] == "/mnt/usb/history.sqlite"
    assert loaded["storage"]["state_database_path"] == "state/ems_state.sqlite"
    assert "database_path" not in loaded["dashboard"]


def test_the_upgrade_moves_a_chosen_path_and_never_trades_it_for_the_default():
    plan = cfg.build_config_upgrade_plan(json.loads(json.dumps(LEGACY)), None)

    upgraded = plan["upgraded_config"]
    assert upgraded["storage"]["history_database_path"] == "/mnt/usb/history.sqlite"
    assert upgraded["storage"]["state_database_path"] == "state/ems_state.sqlite"
    assert upgraded["storage"]["runtime_state_path"] == "state/rt.json"
    assert "database_path" not in upgraded["dashboard"]
    added = [item["path"] for item in plan["add"]]
    assert not [
        path for path in added
        if path.startswith("storage.") and not path.startswith("storage._") and path != "storage.frost_trace_location"
    ]
    assert [change["value"] for change in plan["migrate"] if change["path"] == "storage"] == [
        'system.runtime_state_path -> storage.runtime_state_path ("state/rt.json")',
        'dashboard.database_path -> storage.history_database_path ("/mnt/usb/history.sqlite")',
        'battery_full_charge_assist.state_database_path -> storage.state_database_path ("state/ems_state.sqlite")',
    ]


def test_the_upgrade_adds_the_database_defaults_but_never_a_runtime_state_path_or_a_live_dir():
    upgraded = cfg.build_config_upgrade_plan({"system": {}}, None)["upgraded_config"]

    assert upgraded["storage"]["history_database_path"] == "data/ems_dashboard.sqlite"
    assert upgraded["storage"]["state_database_path"] == "data/ems_state.sqlite"
    assert "runtime_state_path" not in upgraded["storage"]
    assert "live_dir" not in upgraded["storage"]


def test_the_live_files_go_to_live_beside_the_runtime_state_unless_storage_names_a_directory(tmp_path):
    runtime = tmp_path / "data" / "runtime-state.json"

    assert storage.live_dir({}, runtime, tmp_path) == str(tmp_path / "data" / "live")
    assert storage.live_dir({"storage": {"live_dir": "/run/ems"}}, runtime, tmp_path) == "/run/ems"
    assert storage.live_dir({"storage": {"live_dir": "ram"}}, runtime, tmp_path) == str(tmp_path / "ram")
    assert paths.configured_live_dir({}, tmp_path) == str(tmp_path / "data" / "live")
    assert paths.configured_live_dir({"storage": {"runtime_state_path": "state/rt.json"}}, tmp_path) == str(
        tmp_path / "state" / "live"
    )


def _mountinfo(tmp_path, *mounts):
    lines = [
        f"{index} 1 0:{index} / {point} rw,relatime shared:{index} - {fstype} {fstype} rw"
        for index, (point, fstype) in enumerate(mounts, start=20)
    ]
    path = tmp_path / "mountinfo"
    path.write_text("\n".join(lines) + "\n")
    return str(path)


def test_the_filesystem_is_that_of_the_deepest_mount_holding_the_path(tmp_path):
    (tmp_path / "data" / "live").mkdir(parents=True)
    mountinfo = _mountinfo(
        tmp_path,
        ("/", "ext4"),
        (str(tmp_path), "zfs"),
        (str(tmp_path / "data" / "live"), "tmpfs"),
        (str(tmp_path / "data") + "\\040x", "vfat"),
    )

    assert storage.mount_filesystem(tmp_path / "data" / "live" / "control-status.json", mountinfo) == "tmpfs"
    assert storage.mount_filesystem(tmp_path / "data" / "runtime-state.json", mountinfo) == "zfs"
    assert storage.mount_filesystem(tmp_path / "data" / "liver", mountinfo) == "zfs"
    assert storage.mount_filesystem("/etc/hostname", mountinfo) == "ext4"
    assert storage.mount_filesystem(tmp_path, str(tmp_path / "missing")) is None


def test_a_mount_point_with_a_space_is_read_as_the_kernel_escapes_it(tmp_path):
    (tmp_path / "usb stick").mkdir()
    mountinfo = _mountinfo(tmp_path, ("/", "ext4"), (str(tmp_path / "usb\\040stick"), "vfat"))

    assert storage.mount_filesystem(tmp_path / "usb stick" / "h.sqlite", mountinfo) == "vfat"


def test_only_a_target_that_must_survive_a_reboot_is_named_on_ram(tmp_path):
    (tmp_path / "ram").mkdir()
    mountinfo = _mountinfo(tmp_path, ("/", "ext4"), (str(tmp_path / "ram"), "tmpfs"))
    targets = {
        "live_dir": tmp_path / "ram" / "live",
        "runtime_state_path": tmp_path / "ram" / "runtime-state.json",
        "history_database_path": tmp_path / "disk" / "h.sqlite",
        "state_database_path": tmp_path / "ram" / "s.sqlite",
    }

    found = storage.volatile_targets(targets, mountinfo)

    assert [(target.key, filesystem) for target, _path, filesystem in found] == [
        ("runtime_state_path", "tmpfs"),
        ("state_database_path", "tmpfs"),
    ]


def test_a_reader_takes_the_newer_of_the_live_file_and_an_older_ems_s(tmp_path):
    import os

    live, legacy = tmp_path / "data" / "live", tmp_path / "data"
    legacy.mkdir()

    assert paths.readable_live_file(live, legacy, "control-status.json") == live / "control-status.json"
    (legacy / "control-status.json").write_text("{}")
    assert paths.readable_live_file(live, legacy, "control-status.json") == legacy / "control-status.json"
    live.mkdir()
    (live / "control-status.json").write_text("{}")
    os.utime(legacy / "control-status.json", (1_000, 1_000))
    assert paths.readable_live_file(live, legacy, "control-status.json") == live / "control-status.json"
    os.utime(live / "control-status.json", (500, 500))
    assert paths.readable_live_file(live, legacy, "control-status.json") == legacy / "control-status.json"


SNAPSHOT = json.dumps({"schema_version": 1, "written_at": "2026-01-01T00:00:00Z", "devices": {}})
MQTT_STATUS = json.dumps({"written_at": 1, "status": {"brokers": []}})
FORECAST_STATUS = json.dumps({"schema_version": 1, "state": "off", "updated_at": 1, "snapshot": None})


def test_a_live_start_removes_the_live_files_an_older_release_wrote_elsewhere(tmp_path):
    data = tmp_path / "data"
    (data / "live").mkdir(parents=True)
    (data / "control-status.json").write_text(SNAPSHOT)
    (data / "zendure-mqtt-status.json").write_text(MQTT_STATUS)
    (data / "live" / "control-status.json").write_text(SNAPSHOT)

    removed = paths.retire_legacy_live_files(data / "runtime-state.json", data, data / "live")

    assert sorted(removed) == [str(data / "control-status.json"), str(data / "zendure-mqtt-status.json")]
    assert (data / "live" / "control-status.json").exists()
    assert paths.retire_legacy_live_files(data / "runtime-state.json", data, data / "live") == []


def test_a_live_start_removes_the_snapshot_a_release_before_v0_11_left_in_the_installation_root(tmp_path):
    data = tmp_path / "data"
    (data / "live").mkdir(parents=True)
    (tmp_path / "control-status.json").write_text(SNAPSHOT)

    removed = paths.retire_legacy_live_files(data / "runtime-state.json", data, data / "live", install_root=tmp_path)

    assert removed == [str(tmp_path / "control-status.json")]


def test_a_live_directory_named_elsewhere_retires_the_files_in_the_default_one(tmp_path):
    data = tmp_path / "data"
    (data / "live").mkdir(parents=True)
    (tmp_path / "ram").mkdir()
    (data / "live" / "control-status.json").write_text(SNAPSHOT)
    (data / "live" / "zendure-mqtt-status.json").write_text(MQTT_STATUS)
    (data / "live" / "forecast-status.json").write_text(FORECAST_STATUS)
    (tmp_path / "ram" / "control-status.json").write_text(SNAPSHOT)
    (tmp_path / "ram" / "forecast-status.json").write_text(FORECAST_STATUS)

    removed = paths.retire_legacy_live_files(data / "runtime-state.json", data, tmp_path / "ram")

    assert sorted(removed) == [
        str(data / "live" / "control-status.json"),
        str(data / "live" / "forecast-status.json"),
        str(data / "live" / "zendure-mqtt-status.json"),
    ]
    assert (tmp_path / "ram" / "control-status.json").exists()
    assert (tmp_path / "ram" / "forecast-status.json").exists()


def test_a_link_in_the_default_live_directory_is_never_removed(tmp_path):
    data = tmp_path / "data"
    (data / "live").mkdir(parents=True)
    (tmp_path / "ram").mkdir()
    (tmp_path / "ram" / "control-status.json").write_text(SNAPSHOT)
    (data / "live" / "control-status.json").symlink_to(tmp_path / "ram" / "control-status.json")

    assert paths.retire_legacy_live_files(data / "runtime-state.json", data, tmp_path / "ram") == []
    assert (data / "live" / "control-status.json").is_symlink()


def test_a_file_an_ems_did_not_write_is_never_removed(tmp_path):
    (tmp_path / "control-status.json").write_text(json.dumps({"mine": True}))
    (tmp_path / "zendure-mqtt-status.json").write_text(SNAPSHOT)
    (tmp_path / "live").mkdir()
    (tmp_path / "live" / "forecast-status.json").write_text(SNAPSHOT)

    assert paths.retire_legacy_live_files(tmp_path / "runtime-state.json", tmp_path, tmp_path / "ram") == []
    assert (tmp_path / "control-status.json").exists()
    assert (tmp_path / "zendure-mqtt-status.json").exists()
    assert (tmp_path / "live" / "forecast-status.json").exists()


def test_a_live_directory_that_is_the_older_place_keeps_its_files(tmp_path):
    (tmp_path / "control-status.json").write_text(SNAPSHOT)
    (tmp_path / "zendure-mqtt-status.json").write_text(MQTT_STATUS)

    assert paths.retire_legacy_live_files(tmp_path / "runtime-state.json", tmp_path, tmp_path) == []
    assert (tmp_path / "control-status.json").exists()


ROOT = Path(__file__).resolve().parents[1]
LEGACY_READ = re.compile(
    r"(system|dashboard|assist|battery_full_charge_assist|DASHBOARD_CONFIG|BATTERY_FULL_CHARGE_ASSIST_CONFIG)"
    r"[^\n]{0,40}(\.get\(|\[)\s*[\"'](runtime_state_path|database_path|state_database_path)[\"']"
)
READS_THE_OLDER_KEY_ITSELF = {
    ("ems/paths.py", 'system.get("runtime_state_path"'),
    ("ems/diagnostics.py", "assist.get('state_database_path'"),
}


def test_no_reader_takes_an_older_key_but_through_storage():
    found = []
    for path in sorted(
        [*ROOT.glob("ems/**/*.py"), *ROOT.glob("admin/**/*.py"), *ROOT.glob("dashboard/**/*.py"),
         *ROOT.glob("scripts/*.py"), ROOT / "emsctl.py", ROOT / "ems-solarflow-api-control.py"]
    ):
        relative = str(path.relative_to(ROOT))
        for match in LEGACY_READ.finditer(path.read_text(encoding="utf-8")):
            text = " ".join(match.group(0).split())
            if not any(relative == file and snippet in text for file, snippet in READS_THE_OLDER_KEY_ITSELF):
                found.append(f"{relative}: {text}")

    assert found == []


def _meminfo(tmp_path, total_mb, available_mb, swap_total_mb=0, swap_free_mb=0):
    path = tmp_path / "meminfo"
    path.write_text(
        f"MemTotal:       {total_mb * 1024} kB\n"
        f"MemFree:        {available_mb * 512} kB\n"
        f"MemAvailable:   {available_mb * 1024} kB\n"
        f"SwapTotal:      {swap_total_mb * 1024} kB\n"
        f"SwapFree:       {swap_free_mb * 1024} kB\n"
    )
    return str(path)


def test_the_memory_is_read_as_the_kernel_reports_it(tmp_path):
    assert storage.memory(_meminfo(tmp_path, 1024, 600, 512, 500)) == storage.Memory(1024, 600, 512, 500)
    assert storage.memory(str(tmp_path / "missing")) is None


def _ram_disk(tmp_path):
    (tmp_path / "ram").mkdir()
    return _mountinfo(tmp_path, ("/", "ext4"), (str(tmp_path / "ram"), "tmpfs"))


@pytest.mark.parametrize(
    ("usage", "codes"),
    [
        ((16, 1), ["memory"]),
        ((512, 1), ["memory", "storage_ram_unbounded"]),
        ((16, 14), ["memory", "storage_ram_full"]),
    ],
    ids=["bounded", "half-the-memory", "nearly-full"],
)
def test_a_ram_disk_that_may_take_too_much_memory_or_is_nearly_full_is_named(tmp_path, usage, codes):
    mountinfo = _ram_disk(tmp_path)
    meminfo = _meminfo(tmp_path, 1024, 600, 512, 500)
    paths = {"live_dir": tmp_path / "ram" / "live", "history_database_path": tmp_path / "disk" / "h.sqlite"}

    found = storage.ram_findings(paths, mountinfo, meminfo, space=lambda path: usage)

    assert [code for _level, code, _message, _details in found] == codes
    assert found[0][2] == "Memory: 600 of 1024 MB available, swap 12 of 512 MB in use"
    if len(found) > 1:
        assert found[1][0] == "warning" and found[1][3]["target"] == "live_dir"


def test_a_memory_nearly_used_up_is_named_whatever_the_storage(tmp_path):
    found = storage.ram_findings({}, _mountinfo(tmp_path, ("/", "ext4")), _meminfo(tmp_path, 1024, 90, 512, 100))

    assert [(level, code) for level, code, _message, _details in found] == [("ok", "memory"), ("warning", "memory_low")]
    assert "Only 90 of 1024 MB memory available (swap 412 MB in use)" in found[1][2]


def test_without_a_readable_memory_nothing_is_said_about_it(tmp_path):
    mountinfo = _ram_disk(tmp_path)

    found = storage.ram_findings(
        {"live_dir": tmp_path / "ram"}, mountinfo, str(tmp_path / "missing"), space=lambda path: (16, 15)
    )

    assert [code for _level, code, _message, _details in found] == ["storage_ram_full"]


def test_a_ram_disk_mounted_over_another_on_the_same_point_is_seen(tmp_path):
    (tmp_path / "live").mkdir()
    mountinfo = _mountinfo(tmp_path, ("/", "ext4"), (str(tmp_path / "live"), "ext4"), (str(tmp_path / "live"), "tmpfs"))

    assert storage.mount_filesystem(tmp_path / "live" / "control-status.json", mountinfo) == "tmpfs"


def test_a_mount_table_with_a_name_that_is_no_utf_8_is_still_read(tmp_path):
    path = tmp_path / "mountinfo"
    path.write_bytes(b"20 1 0:20 / / rw - ext4 ext4 rw\n21 1 0:21 / /mnt/k\xe4se rw - vfat vfat rw\n")

    assert storage.mount_filesystem(tmp_path, str(path)) == "ext4"


@pytest.mark.parametrize(
    ("total_mb", "available_mb", "low"),
    [(1024, 151, False), (1024, 149, True), (4096, 410, False), (4096, 409, True)],
)
def test_the_memory_counts_as_low_below_a_tenth_or_150_mb(tmp_path, total_mb, available_mb, low):
    found = storage.ram_findings({}, _mountinfo(tmp_path, ("/", "ext4")), _meminfo(tmp_path, total_mb, available_mb))

    assert ("memory_low" in [code for _level, code, _message, _details in found]) is low


def test_one_ram_disk_holding_several_targets_is_named_once(tmp_path):
    mountinfo = _ram_disk(tmp_path)
    paths_on_it = {"live_dir": tmp_path / "ram" / "live", "runtime_state_path": tmp_path / "ram" / "rt.json"}

    found = storage.ram_findings(paths_on_it, mountinfo, _meminfo(tmp_path, 1024, 600), space=lambda path: (512, 1))

    unbounded = [entry for entry in found if entry[1] == "storage_ram_unbounded"]
    assert len(unbounded) == 1
    assert unbounded[0][2].startswith("Live files and Runtime state: the RAM disk")
    assert unbounded[0][3]["targets"] == ["live_dir", "runtime_state_path"]


def test_an_empty_older_key_lets_the_upgrade_add_and_show_the_default():
    plan = cfg.build_config_upgrade_plan({"dashboard": {"database_path": ""}}, None)

    assert plan["upgraded_config"]["storage"]["history_database_path"] == "data/ems_dashboard.sqlite"
    assert "storage.history_database_path" in [item["path"] for item in plan["add"]]


def test_the_dashboard_history_is_written_only_while_the_dashboard_is_on():
    every = [target.key for target in storage.TARGETS]

    assert storage.written_targets({}) == every
    assert storage.written_targets({"dashboard": {"enabled": False}}) == [key for key in every if key != "history_database_path"]
    for switched_off in ("off", "false", 0, "disabled"):
        assert "history_database_path" not in storage.written_targets({"dashboard": {"enabled": switched_off}})
    assert storage.written_targets({"dashboard": {"enabled": "on"}}) == every


def test_two_ram_disks_of_the_same_size_are_named_apart(tmp_path):
    (tmp_path / "shm").mkdir()
    (tmp_path / "tmp").mkdir()
    mountinfo = _mountinfo(tmp_path, ("/", "ext4"), (str(tmp_path / "shm"), "tmpfs"), (str(tmp_path / "tmp"), "tmpfs"))
    targets = {"live_dir": tmp_path / "shm" / "live", "state_database_path": tmp_path / "tmp" / "s.sqlite"}

    found = storage.ram_findings(targets, mountinfo, _meminfo(tmp_path, 1024, 600), space=lambda path: (512, 1))

    unbounded = [(entry[3]["mount_point"], entry[3]["targets"]) for entry in found if entry[1] == "storage_ram_unbounded"]
    assert unbounded == [(str(tmp_path / "shm"), ["live_dir"]), (str(tmp_path / "tmp"), ["state_database_path"])]


def test_a_file_without_the_time_an_ems_writes_is_never_removed(tmp_path):
    (tmp_path / "control-status.json").write_text(json.dumps({"schema_version": 1}))
    (tmp_path / "zendure-mqtt-status.json").write_text(json.dumps({"status": {}}))

    assert paths.retire_legacy_live_files(tmp_path / "runtime-state.json", tmp_path, tmp_path / "live") == []


def test_a_frost_trace_in_ram_is_neither_a_volatile_target_nor_a_ram_disk_finding(tmp_path):
    mountinfo = _ram_disk(tmp_path)
    paths = {"frost_trace_dir": tmp_path / "ram" / "frost", "history_database_path": tmp_path / "ram" / "h.sqlite"}

    volatile = storage.volatile_targets(paths, mountinfo)
    found = storage.ram_findings(paths, mountinfo, _meminfo(tmp_path, 1024, 600), space=lambda path: (512, 500))

    assert [target.key for target, _path, _filesystem in volatile] == ["history_database_path"]
    assert all(details.get("targets", ["history_database_path"]) == ["history_database_path"] for _level, _code, _message, details in found)
    assert {code for _level, code, _message, _details in found} >= {"storage_ram_unbounded"}

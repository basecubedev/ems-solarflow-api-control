# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The frost recorder: what a cold battery and the EMS did, kept for a support bundle.

It records only while a pack is cold or the device reports a battery too cold,
heating or in error: on a change of the slow values, every ten minutes, and
for every write the EMS sends meanwhile. The whole report goes with the start,
the end and every change of a flag or a mode.
"""

import json
import logging
from dataclasses import replace
from types import SimpleNamespace

import pytest

from ems import frost_recorder as fr
from ems.models import PackCells
from tests.test_ac_charge_regulator import Harness, charging_device
from tests.test_write_gates import state

pytestmark = pytest.mark.unit

REPORT = {"properties": {"heatState": 0, "lowTemperature": 1}, "packData": [{"sn": "PACK-SN", "maxTemp": 2741}]}


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


def _cold(temp=1.0, **changes):
    pack = PackCells(pack=1, cell_min_v=3.2, cell_max_v=3.3, temp_c=temp, soc=30.0)
    return replace(state(soc=30, solar=0, output=0), battery_packs=(pack,), **changes)


def _recorder(tmp_path, **kwargs):
    clock = Clock()
    return fr.FrostRecorder(fr.Placement(True, tmp_path / "frost-trace.jsonl"), clock=clock, **kwargs), clock


def _entries(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def test_a_warm_battery_leaves_no_trace(tmp_path):
    recorder, _clock = _recorder(tmp_path)

    recorder.observe("WR1", _cold(10.0), REPORT)
    recorder.wrote("WR1", {"outputLimit": 100}, True)

    assert not (tmp_path / "frost-trace.jsonl").exists()


def test_a_cold_pack_starts_the_trace_with_the_whole_report_and_only_a_warm_one_ends_it(tmp_path):
    recorder, clock = _recorder(tmp_path)

    recorder.observe("WR1", _cold(1.0), REPORT)
    clock.now += 5
    recorder.observe("WR1", _cold(3.0), REPORT)
    clock.now += 5
    recorder.observe("WR1", _cold(4.0), REPORT)
    clock.now += 5
    recorder.observe("WR1", _cold(4.0), REPORT)

    entries = _entries(tmp_path / "frost-trace.jsonl")
    assert [entry["event"] for entry in entries] == ["cold", "change", "warm"]
    assert entries[0]["device"] == "WR1"
    assert entries[0]["at"] == 1_800_000_000.0
    assert entries[0]["report"] == REPORT
    assert entries[0]["values"]["packs"] == [{"pack": 1, "temp_c": 1, "soc": 30}]
    assert "report" not in entries[1]
    assert entries[2]["report"] == REPORT


def test_a_flag_brings_the_report_and_power_that_moves_alone_writes_nothing(tmp_path):
    recorder, clock = _recorder(tmp_path)

    recorder.observe("WR1", _cold(0.0), REPORT)
    clock.now += 5
    recorder.observe("WR1", _cold(0.0, solar=40, output=30), REPORT)
    clock.now += 5
    recorder.observe("WR1", _cold(0.0, heat_state=1), REPORT)
    clock.now += 5
    recorder.observe("WR1", _cold(0.0, heat_state=1, soc=29), REPORT)

    entries = _entries(tmp_path / "frost-trace.jsonl")
    assert [entry["event"] for entry in entries] == ["cold", "change", "change"]
    assert entries[1]["values"]["heat_state"] == 1
    assert entries[1]["report"] == REPORT
    assert entries[2]["values"]["soc"] == 29
    assert "report" not in entries[2]
    assert entries[0]["flow"]["solar"] == 0


def test_a_battery_still_cold_writes_its_values_again_every_ten_minutes(tmp_path):
    recorder, clock = _recorder(tmp_path)

    recorder.observe("WR1", _cold(0.0), REPORT)
    clock.now += fr.STILL_SECONDS - 1
    recorder.observe("WR1", _cold(0.0, solar=55), REPORT)
    clock.now += 1
    recorder.observe("WR1", _cold(0.0, solar=60), REPORT)

    entries = _entries(tmp_path / "frost-trace.jsonl")
    assert [entry["event"] for entry in entries] == ["cold", "still"]
    assert entries[1]["flow"]["solar"] == 60


def test_a_flag_alone_starts_the_trace_where_no_pack_names_a_temperature(tmp_path):
    recorder, _clock = _recorder(tmp_path)

    recorder.observe("WR1", replace(state(soc=30), battery_packs=(), low_temp=1), None)

    assert [entry["event"] for entry in _entries(tmp_path / "frost-trace.jsonl")] == ["cold"]


def test_writes_are_kept_only_while_their_device_is_watched(tmp_path):
    recorder, clock = _recorder(tmp_path)

    recorder.wrote("WR1", {"outputLimit": 10}, True)
    recorder.observe("WR1", _cold(0.0), REPORT)
    clock.now += 1
    recorder.wrote("WR1", {"acMode": 1, "inputLimit": 50}, False)
    recorder.wrote("WR2", {"outputLimit": 10}, True)

    entries = _entries(tmp_path / "frost-trace.jsonl")
    assert [entry["event"] for entry in entries] == ["cold", "write"]
    assert entries[1] == {"at": 1_800_000_001.0, "device": "WR1", "event": "write", "properties": {"acMode": 1, "inputLimit": 50}, "ok": False}


def test_the_trace_rotates_at_its_size_and_keeps_one_older_file(tmp_path):
    recorder, clock = _recorder(tmp_path, max_bytes=2000)

    recorder.observe("WR1", _cold(0.0), REPORT)
    for index in range(100):
        clock.now += 1
        recorder.wrote("WR1", {"outputLimit": index}, True)

    current = tmp_path / "frost-trace.jsonl"
    older = tmp_path / "frost-trace.1.jsonl"
    assert current.stat().st_size <= 2000
    assert older.stat().st_size <= 2000
    assert _entries(current)[-1]["properties"] == {"outputLimit": 99}
    assert _entries(older)[-1]["at"] < _entries(current)[0]["at"]


def test_a_trace_that_cannot_be_written_is_named_once_and_never_stops_the_loop(tmp_path, caplog):
    blocked = tmp_path / "frost-trace.jsonl"
    blocked.mkdir()
    recorder = fr.FrostRecorder(fr.Placement(True, blocked), clock=Clock())

    with caplog.at_level(logging.WARNING):
        recorder.observe("WR1", _cold(0.0), REPORT)
        recorder.wrote("WR1", {"outputLimit": 10}, True)

    assert caplog.text.count("event=frost_trace_unwritten") == 1


def test_attach_hands_each_device_s_writes_to_the_recorder():
    written = []
    recorder = SimpleNamespace(wrote=lambda name, properties, ok: written.append((name, properties, ok)))
    devices = [SimpleNamespace(name="WR1"), SimpleNamespace(name="WR2")]

    fr.attach(recorder, devices)
    devices[1].write_observer({"acMode": 1}, True)

    assert written == [("WR2", {"acMode": 1}, True)]


def test_the_control_loop_hands_each_fresh_report_to_the_recorder():
    observed = []
    dev = charging_device("WR1")
    dev.last_report = REPORT
    harness = Harness([dev], load=0)
    harness.controller.frost_recorder = SimpleNamespace(observe=lambda name, item, report: observed.append((name, item.soc, report)))

    harness.run(cycles=1, states=[_cold(0.0)])

    assert observed == [("WR1", 30, REPORT)]


def test_a_report_the_recorder_cannot_read_is_named_once_and_never_reaches_the_loop_or_the_write(tmp_path, caplog):
    recorder, _clock = _recorder(tmp_path)
    broken = SimpleNamespace(battery_packs=(SimpleNamespace(pack=1, temp_c="cold", soc=None),), heat_state=None, low_temp=None, error_flag=None)

    with caplog.at_level(logging.WARNING):
        recorder.observe("WR1", broken, REPORT)
        recorder.observe("WR1", broken, REPORT)
        recorder.wrote("WR1", object(), True)

    assert caplog.text.count("event=frost_trace_failed") == 1


def test_a_report_without_pack_temperatures_keeps_a_cold_device_watched(tmp_path):
    """A pack whose BMS falls silent in the cold is the case looked for, not a warm battery."""

    recorder, clock = _recorder(tmp_path)

    recorder.observe("WR1", _cold(-2.0), REPORT)
    clock.now += 5
    recorder.observe("WR1", replace(_cold(-2.0), battery_packs=()), REPORT)
    clock.now += 5
    recorder.observe("WR1", _cold(5.0), REPORT)

    assert [entry["event"] for entry in _entries(tmp_path / "frost-trace.jsonl")] == ["cold", "change", "warm"]


def test_a_pack_at_exactly_the_cold_mark_starts_the_trace(tmp_path):
    recorder, _clock = _recorder(tmp_path)

    recorder.observe("WR1", _cold(fr.COLD_C), REPORT)

    assert [entry["event"] for entry in _entries(tmp_path / "frost-trace.jsonl")] == ["cold"]


@pytest.mark.parametrize("flag", ["heat_state", "low_temp", "error_flag"])
def test_each_flag_alone_starts_the_trace_on_a_warm_pack(tmp_path, flag):
    """An alarm that stays set once the packs are warm is one of the things looked for."""

    recorder, _clock = _recorder(tmp_path)

    recorder.observe("WR1", _cold(20.0, **{flag: 1}), REPORT)

    assert [entry["event"] for entry in _entries(tmp_path / "frost-trace.jsonl")] == ["cold"]


@pytest.mark.parametrize("enabled", [True, False], ids=["live", "simulation_or_replay"])
def test_build_gives_a_recorder_attached_to_the_devices_only_when_enabled(tmp_path, enabled):
    devices = [SimpleNamespace(name="WR1")]

    recorder = fr.build(fr.Placement(True, tmp_path / "frost-trace.jsonl"), devices, enabled=enabled)

    assert (recorder is not None) is enabled
    assert hasattr(devices[0], "write_observer") is enabled


def test_a_watch_a_flag_alone_started_ends_with_the_flag_where_no_pack_names_a_temperature(tmp_path):
    """Missing temperatures hold only a watch a cold pack started or held; otherwise it would never end."""

    recorder, clock = _recorder(tmp_path)
    silent = replace(state(soc=30), battery_packs=())

    recorder.observe("WR1", replace(silent, error_flag=1), REPORT)
    clock.now += 5
    recorder.observe("WR1", silent, REPORT)
    clock.now += 5
    recorder.wrote("WR1", {"outputLimit": 10}, True)

    assert [entry["event"] for entry in _entries(tmp_path / "frost-trace.jsonl")] == ["cold", "warm"]


def test_a_pack_that_turns_cold_within_the_same_whole_degree_still_holds_a_flag_started_watch(tmp_path):
    """2.4 °C and 1.6 °C round alike, yet the second is cold: the watch remembers it when the packs fall silent."""

    recorder, clock = _recorder(tmp_path)

    recorder.observe("WR1", _cold(2.4, error_flag=1), REPORT)
    clock.now += 5
    recorder.observe("WR1", _cold(1.6, error_flag=1), REPORT)
    clock.now += 5
    recorder.observe("WR1", replace(state(soc=30, solar=0, output=0), battery_packs=()), REPORT)

    assert [entry["event"] for entry in _entries(tmp_path / "frost-trace.jsonl")] == ["cold", "change"]


def _installation(tmp_path, monkeypatch):
    monkeypatch.setattr(fr, "RAM_ROOT", str(tmp_path / "shm"))
    (tmp_path / "shm").mkdir()
    runtime = tmp_path / "data" / "runtime-state.json"
    runtime.parent.mkdir()
    return runtime


def _line(at, event="write"):
    return json.dumps({"at": at, "device": "WR1", "event": event}, separators=(",", ":"), sort_keys=True)


def _write_trace(path, *ats, older=()):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{_line(at)}\n" for at in ats), encoding="utf-8")
    if older:
        fr.older_path(path).write_text("".join(f"{_line(at)}\n" for at in older), encoding="utf-8")


def _ats(path):
    return [entry["at"] for entry in _entries(path)]


@pytest.mark.parametrize(
    ("settings", "own", "expected", "private"),
    [
        ({}, None, "ram", True),
        ({"frost_recorder_location": "disk"}, "usb", "data/diagnostics", False),
        ({"frost_recorder_location": "ram"}, None, "ram", True),
        ({"frost_recorder_location": "path"}, "usb", "usb", False),
        ({"frost_recorder_location": "path"}, None, "data/diagnostics", False),
        ({"frost_recorder_location": "usb-stick"}, "usb", "ram", True),
    ],
    ids=["default", "disk", "ram", "own_path", "own_path_unnamed", "unknown"],
)
def test_the_location_places_the_trace_and_names_every_other_place_one_may_lie(tmp_path, monkeypatch, settings, own, expected, private):
    runtime = _installation(tmp_path, monkeypatch)
    ram = fr.ram_dir(runtime)
    own_dir = tmp_path / own if own else None

    placed = fr.placement(settings, runtime, own_dir)

    where = ram if expected == "ram" else tmp_path / expected
    assert placed.path == where / "frost-trace.jsonl"
    assert placed.private is private
    everywhere = {tmp_path / "data" / "frost-trace.jsonl", tmp_path / "data" / "diagnostics" / "frost-trace.jsonl", ram / "frost-trace.jsonl"}
    if own_dir:
        everywhere.add(own_dir / "frost-trace.jsonl")
    assert set(placed.others) == everywhere - {placed.path}


@pytest.mark.parametrize(("value", "on"), [(True, True), (False, False), (None, False), ("on", False), (1, False)])
def test_only_a_true_switch_runs_the_recorder(tmp_path, value, on):
    assert fr.placement({"frost_recorder": value}, tmp_path / "runtime-state.json").enabled is on


def test_each_installation_gets_a_ram_directory_of_its_own(tmp_path):
    first = fr.ram_dir(tmp_path / "a" / "runtime-state.json")

    assert first == fr.ram_dir(tmp_path / "a" / "runtime-state.json")
    assert first != fr.ram_dir(tmp_path / "b" / "runtime-state.json")
    assert first.parent == fr.Path(fr.RAM_ROOT) and first.name.startswith("ems-solarflow-")


def test_a_switched_off_recorder_writes_nothing_and_starts_afresh_when_switched_on(tmp_path, monkeypatch, caplog):
    runtime = _installation(tmp_path, monkeypatch)
    settings = {"frost_recorder": True, "frost_recorder_location": "disk"}
    recorder = fr.FrostRecorder(lambda: fr.placement(settings, runtime), clock=Clock())
    trace = tmp_path / "data" / "diagnostics" / "frost-trace.jsonl"

    with caplog.at_level(logging.INFO):
        recorder.observe("WR1", _cold(0.0), REPORT)
        settings["frost_recorder"] = False
        recorder.wrote("WR1", {"outputLimit": 5}, True)
        recorder.observe("WR1", _cold(0.0), REPORT)
        recorder.wrote("WR1", {"outputLimit": 10}, True)
        recorder.observe("WR1", _cold(5.0))
        settings["frost_recorder"] = True
        recorder.wrote("WR1", {"outputLimit": 20}, True)
        recorder.observe("WR1", _cold(0.0), REPORT)

    assert [entry["event"] for entry in _entries(trace)] == ["cold", "cold"]
    assert caplog.text.count("event=frost_recorder ") == 3
    assert f"enabled=False path={trace}" in caplog.text


def test_a_switched_off_recorder_writes_nothing_from_its_first_report(tmp_path, monkeypatch):
    runtime = _installation(tmp_path, monkeypatch)
    recorder = fr.build(lambda: fr.placement({}, runtime), [SimpleNamespace(name="WR1")], enabled=True)

    recorder.observe("WR1", _cold(0.0), REPORT)
    recorder.wrote("WR1", {"outputLimit": 10}, True)

    assert not (tmp_path / "data" / "diagnostics").exists()
    assert sorted(path.name for path in (tmp_path / "data").iterdir()) == []


def test_the_trace_beside_the_runtime_state_moves_at_the_first_report_while_the_recorder_is_off(tmp_path, monkeypatch):
    runtime = _installation(tmp_path, monkeypatch)
    _write_trace(tmp_path / "data" / "frost-trace.jsonl", 3, 4, older=(1, 2))
    recorder = fr.FrostRecorder(lambda: fr.placement({"frost_recorder": False}, runtime), clock=Clock())

    recorder.observe("WR1", _cold(5.0))

    assert not fr.ram_dir(runtime).exists()
    moved = tmp_path / "data" / "diagnostics" / "frost-trace.jsonl"
    assert _ats(fr.older_path(moved)) + _ats(moved) == [1, 2, 3, 4]
    assert not (tmp_path / "data" / "frost-trace.jsonl").exists()
    assert not (tmp_path / "data" / "frost-trace.1.jsonl").exists()


def test_a_new_location_takes_the_trace_along_and_merges_it_with_one_there_oldest_first(tmp_path, monkeypatch):
    runtime = _installation(tmp_path, monkeypatch)
    settings = {"frost_recorder": True, "frost_recorder_location": "disk"}
    own = tmp_path / "usb"
    recorder = fr.FrostRecorder(lambda: fr.placement(settings, runtime, own), clock=Clock())
    disk = tmp_path / "data" / "diagnostics" / "frost-trace.jsonl"
    _write_trace(disk, 1, 3)
    _write_trace(own / "frost-trace.jsonl", 2)

    recorder.observe("WR1", _cold(5.0))
    settings["frost_recorder_location"] = "path"
    recorder.observe("WR1", _cold(5.0))

    assert _ats(own / "frost-trace.jsonl") == [1, 2, 3]
    assert not disk.exists()


def test_gathering_keeps_the_newest_entries_within_both_files_once_each(tmp_path):
    target = tmp_path / "to" / "frost-trace.jsonl"
    source = tmp_path / "from" / "frost-trace.jsonl"
    _write_trace(source, *range(10, 20), older=range(0, 10))
    _write_trace(target, 15, 25)
    size = len(_line(10)) + 1

    assert fr.gather(target, (source,), max_bytes=size * 4) == []

    assert _ats(target) == [17, 18, 19, 25]
    assert _ats(fr.older_path(target)) == [13, 14, 15, 16]
    assert not source.exists() and not fr.older_path(source).exists()
    assert fr.gather(target, (source,)) == []


def test_the_ram_directory_is_made_for_this_user_alone(tmp_path, monkeypatch):
    runtime = _installation(tmp_path, monkeypatch)
    recorder = fr.FrostRecorder(lambda: fr.placement({"frost_recorder": True, "frost_recorder_location": "ram"}, runtime), clock=Clock())

    recorder.observe("WR1", _cold(0.0), REPORT)

    ram = fr.ram_dir(runtime)
    assert (ram.stat().st_mode & 0o777) == 0o700
    assert [entry["event"] for entry in _entries(ram / "frost-trace.jsonl")] == ["cold"]


@pytest.mark.parametrize("shape", ["open_to_others", "symlink"])
def test_a_ram_directory_others_could_reach_is_neither_written_nor_read(tmp_path, monkeypatch, caplog, shape):
    runtime = _installation(tmp_path, monkeypatch)
    ram = fr.ram_dir(runtime)
    if shape == "symlink":
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir(mode=0o700)
        ram.symlink_to(elsewhere)
    else:
        ram.mkdir()
        ram.chmod(0o777)
    _write_trace(ram / "frost-trace.jsonl", 1)
    settings = {"frost_recorder": True, "frost_recorder_location": "ram"}
    recorder = fr.FrostRecorder(lambda: fr.placement(settings, runtime), clock=Clock())

    with caplog.at_level(logging.WARNING):
        recorder.observe("WR1", _cold(0.0), REPORT)
        recorder.wrote("WR1", {"outputLimit": 10}, True)
        settings["frost_recorder_location"] = "disk"
        recorder.observe("WR1", _cold(1.0), REPORT)

    assert _ats(ram / "frost-trace.jsonl") == [1]
    assert not fr.readable(ram / "frost-trace.jsonl")
    assert caplog.text.count("event=frost_trace_unwritten") == 1
    assert [entry["event"] for entry in _entries(tmp_path / "data" / "diagnostics" / "frost-trace.jsonl")] == ["change"]


def test_a_trace_that_cannot_be_moved_is_named_once_and_left_where_it_was(tmp_path, monkeypatch, caplog):
    runtime = _installation(tmp_path, monkeypatch)
    legacy = tmp_path / "data" / "frost-trace.jsonl"
    _write_trace(legacy, 1)
    blocked = tmp_path / "data" / "diagnostics"
    blocked.write_text("a file, not a directory", encoding="utf-8")
    recorder = fr.FrostRecorder(lambda: fr.placement({"frost_recorder": True, "frost_recorder_location": "disk"}, runtime), clock=Clock())

    with caplog.at_level(logging.WARNING):
        recorder.observe("WR1", _cold(0.0), REPORT)
        recorder.observe("WR1", _cold(0.0), REPORT)

    assert _ats(legacy) == [1]
    assert caplog.text.count("event=frost_trace_unmoved") == 1
    assert f"path={blocked / 'frost-trace.jsonl'}" in caplog.text


def test_a_disk_trace_that_cannot_be_kept_while_the_recorder_writes_to_ram_names_the_disk_place(tmp_path, monkeypatch, caplog):
    runtime = _installation(tmp_path, monkeypatch)
    _write_trace(tmp_path / "data" / "frost-trace.jsonl", 1)
    blocked = tmp_path / "data" / "diagnostics"
    blocked.write_text("a file, not a directory", encoding="utf-8")
    recorder = fr.FrostRecorder(lambda: fr.placement({"frost_recorder": True, "frost_recorder_location": "ram"}, runtime), clock=Clock())

    with caplog.at_level(logging.WARNING):
        recorder.observe("WR1", _cold(0.0), REPORT)

    assert caplog.text.count("event=frost_trace_unmoved") == 1
    assert f"path={blocked / 'frost-trace.jsonl'}" in caplog.text
    assert _ats(tmp_path / "data" / "frost-trace.jsonl") == [1]
    assert [entry["event"] for entry in _entries(fr.ram_dir(runtime) / "frost-trace.jsonl")] == ["cold"]


def test_the_diagnostics_settings_read_the_recorder_on_and_in_ram_unless_they_say_otherwise():
    from ems import config as cfg

    assert cfg.diagnostics_operating_values({}) == {"frost_recorder": True}
    assert cfg.diagnostics_operating_values({"frost_recorder": "no"}) == {"frost_recorder": False}
    assert cfg.diagnostics_operating_values({"frost_recorder": "maybe", "frost_recorder_location": "disk"}) == {"frost_recorder": True}
    assert cfg.default_runtime_config()["diagnostics"]["frost_recorder"] is True
    assert "frost_trace_location" not in cfg.default_runtime_config()["storage"]


def test_the_runtime_writer_takes_the_recorder_settings_and_refuses_any_other_place():
    from ems import runtime_commands

    assert "diagnostics.frost_recorder" in runtime_commands.OPERATION_SETTING_PATHS
    assert not {path for path in runtime_commands.OPERATION_SETTING_PATHS if path.startswith("diagnostics.") and path != "diagnostics.frost_recorder"}
    assert runtime_commands.validate_section_values("diagnostics", {"frost_recorder": False}) == {"frost_recorder": False}
    with pytest.raises(runtime_commands.RuntimeWriteError):
        runtime_commands.validate_section_values("diagnostics", {"frost_recorder_location": "ram"})


def test_the_template_starts_with_the_recorder_on_in_ram():
    from ems.config_catalog import render_default_template

    template = json.loads(render_default_template())

    assert template["diagnostics"]["frost_recorder"] is True and "frost_recorder_location" not in template["diagnostics"]
    assert "frost_trace_location" not in template["storage"]
    from ems.config_catalog import get_config_feature_field_index

    assert get_config_feature_field_index()["storage.frost_trace_location"]["default"] == "ram"
    assert not {"frost_recorder", "frost_recorder_location"} & set(template["winter"])


def _spy_entries(monkeypatch, refuse=()):
    read = []
    real = fr.entries

    def spy(path, limit=2 * fr.MAX_BYTES):
        read.append(fr.Path(path))
        if fr.Path(path) in refuse:
            raise PermissionError(13, "refused", str(path))
        return real(path, limit)

    monkeypatch.setattr(fr, "entries", spy)
    return read


def test_entries_reads_only_a_regular_file_and_replaces_what_no_utf8_reads(tmp_path):
    import os

    fifo = tmp_path / "fifo.jsonl"
    os.mkfifo(fifo)
    linked = tmp_path / "linked.jsonl"
    _write_trace(tmp_path / "real.jsonl", 1)
    linked.symlink_to(tmp_path / "real.jsonl")
    odd = tmp_path / "odd.jsonl"
    odd.write_bytes(b'{"at":2,"note":"\xff"}\nnot an entry\n' + _line(3).encode() + b"\n")

    for refused in (fifo, linked):
        with pytest.raises(OSError):
            fr.entries(refused)
    assert fr.entries(tmp_path / "missing.jsonl") == []
    assert [json.loads(line)["at"] for line in fr.entries(odd)] == [2, 3]
    assert [json.loads(line)["at"] for line in fr.entries(odd, limit=len(_line(3)) + 1)] == [3]


def test_a_ram_directory_another_user_could_reach_is_never_read_while_a_disk_trace_moves(tmp_path, monkeypatch, caplog):
    import os

    runtime = _installation(tmp_path, monkeypatch)
    ram = fr.ram_dir(runtime)
    ram.mkdir()
    ram.chmod(0o777)
    os.mkfifo(ram / "frost-trace.jsonl")
    _write_trace(tmp_path / "data" / "frost-trace.jsonl", 1)
    read = _spy_entries(monkeypatch)
    recorder = fr.FrostRecorder(lambda: fr.placement({"frost_recorder_location": "ram"}, runtime), clock=Clock())

    with caplog.at_level(logging.WARNING):
        recorder.observe("WR1", _cold(0.0), REPORT)

    assert not [path for path in read if path.parent == ram]
    assert _ats(tmp_path / "data" / "diagnostics" / "frost-trace.jsonl") == [1]
    assert "event=frost_trace_unmoved" not in caplog.text


def test_a_trace_no_utf8_reads_is_moved_once_and_the_recorder_records_after_it(tmp_path, monkeypatch):
    runtime = _installation(tmp_path, monkeypatch)
    legacy = tmp_path / "data" / "frost-trace.jsonl"
    legacy.write_bytes(b'{"at":1,"note":"\xff"}\n')
    calls = []
    real = fr.gather
    monkeypatch.setattr(fr, "gather", lambda *args, **kwargs: calls.append(args) or real(*args, **kwargs))
    recorder = fr.FrostRecorder(lambda: fr.placement({"frost_recorder": True, "frost_recorder_location": "disk"}, runtime), clock=Clock())

    recorder.observe("WR1", _cold(0.0), REPORT)
    recorder.wrote("WR1", {"outputLimit": 10}, True)
    recorder.observe("WR1", _cold(0.0), REPORT)

    trace = tmp_path / "data" / "diagnostics" / "frost-trace.jsonl"
    assert len(calls) == 1
    assert [entry["event"] for entry in _entries(trace)[1:]] == ["cold", "write"]
    assert not legacy.exists()


def test_an_own_path_naming_the_disk_directory_another_way_keeps_the_trace(tmp_path, monkeypatch):
    runtime = _installation(tmp_path, monkeypatch)
    disk = tmp_path / "data" / "diagnostics"
    _write_trace(disk / "frost-trace.jsonl", 2, older=(1,))
    linked = tmp_path / "usb"
    linked.symlink_to(disk)
    settings = {"frost_recorder": True, "frost_recorder_location": "disk"}
    recorder = fr.FrostRecorder(lambda: fr.placement(settings, runtime, linked), clock=Clock())

    recorder.observe("WR1", _cold(5.0))
    settings["frost_recorder_location"] = "path"
    recorder.observe("WR1", _cold(5.0))
    for spelled in (tmp_path / "data" / ".." / "data" / "diagnostics", linked):
        assert fr.gather(spelled / "frost-trace.jsonl", (disk / "frost-trace.jsonl",)) == []

    assert _ats(fr.older_path(disk / "frost-trace.jsonl")) + _ats(disk / "frost-trace.jsonl") == [1, 2]


def test_a_write_that_fails_keeps_the_older_entries_and_every_source(tmp_path, monkeypatch):
    target = tmp_path / "to" / "frost-trace.jsonl"
    source = tmp_path / "from" / "frost-trace.jsonl"
    _write_trace(target, 3, older=(1, 2))
    _write_trace(source, 4)

    def refuse(path, lines):
        raise OSError(28, "No space left on device", str(path))

    monkeypatch.setattr(fr, "_replace", refuse)

    with pytest.raises(OSError):
        fr.gather(target, (source,))

    assert _ats(fr.older_path(target)) == [1, 2] and _ats(target) == [3]
    assert _ats(source) == [4]


def test_a_second_write_that_fails_loses_no_entry_the_limits_keep(tmp_path, monkeypatch):
    target = tmp_path / "to" / "frost-trace.jsonl"
    source = tmp_path / "from" / "frost-trace.jsonl"
    _write_trace(target, 3, 4, older=(1, 2))
    _write_trace(source, 5, 6)
    real = fr._replace
    writes = []

    def second_fails(path, lines):
        writes.append(path)
        if len(writes) == 2:
            raise OSError(28, "No space left on device", str(path))
        real(path, lines)

    monkeypatch.setattr(fr, "_replace", second_fails)

    with pytest.raises(OSError):
        fr.gather(target, (source,), max_bytes=2 * (len(_line(1)) + 1))

    kept = set(_ats(fr.older_path(target))) | set(_ats(target)) | set(_ats(source))
    assert {3, 4, 5, 6} <= kept


def test_a_source_that_cannot_be_read_stays_while_the_others_move_and_is_named_once(tmp_path, monkeypatch, caplog):
    runtime = _installation(tmp_path, monkeypatch)
    legacy = tmp_path / "data" / "frost-trace.jsonl"
    _write_trace(legacy, 1)
    own = tmp_path / "usb"
    _write_trace(own / "frost-trace.jsonl", 2)
    _spy_entries(monkeypatch, refuse=(legacy,))
    settings = {"frost_recorder_location": "disk"}
    recorder = fr.FrostRecorder(lambda: fr.placement(settings, runtime, own), clock=Clock())

    with caplog.at_level(logging.WARNING):
        recorder.observe("WR1", _cold(5.0))
        settings["frost_recorder_location"] = "ram"
        recorder.observe("WR1", _cold(5.0))

    assert _ats(tmp_path / "data" / "diagnostics" / "frost-trace.jsonl") == [2]
    assert not fr.ram_dir(runtime).exists()
    assert _ats(legacy) == [1]
    assert caplog.text.count("event=frost_trace_unmoved") == 1
    assert f"path={legacy}" in caplog.text


def test_the_bundle_reads_no_trace_from_a_ram_directory_another_user_could_reach(tmp_path, monkeypatch):
    from ems import diagnostics

    runtime = _installation(tmp_path, monkeypatch)
    runtime.write_text(json.dumps({"diagnostics": {"frost_recorder_location": "ram"}}), encoding="utf-8")
    ram = fr.ram_dir(runtime)
    _write_trace(ram / "frost-trace.jsonl", 1)

    ram.chmod(0o700)
    assert [json.loads(line)["at"] for line in diagnostics.diagnose_frost_trace({}, str(runtime)).splitlines()] == [1]
    ram.chmod(0o777)
    assert diagnostics.diagnose_frost_trace({}, str(runtime)) == ""


def test_a_move_that_fails_unexpectedly_is_not_tried_again_at_every_report(tmp_path, monkeypatch, caplog):
    runtime = _installation(tmp_path, monkeypatch)
    calls = []

    def broken(*args, **kwargs):
        calls.append(args)
        raise RuntimeError("unexpected")

    monkeypatch.setattr(fr, "gather", broken)
    recorder = fr.FrostRecorder(lambda: fr.placement({"frost_recorder": True, "frost_recorder_location": "disk"}, runtime), clock=Clock())

    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            recorder.observe("WR1", _cold(0.0), REPORT)
            recorder.wrote("WR1", {"outputLimit": 10}, True)

    assert len(calls) == 1
    assert caplog.text.count("event=frost_trace_failed") == 1
    assert [entry["event"] for entry in _entries(tmp_path / "data" / "diagnostics" / "frost-trace.jsonl")] == ["cold", "write", "write"]


def test_a_trace_on_disk_never_moves_into_ram_and_the_bundle_carries_both(tmp_path, monkeypatch):
    from ems import diagnostics

    runtime = _installation(tmp_path, monkeypatch)
    own = tmp_path / "usb"
    _write_trace(tmp_path / "data" / "frost-trace.jsonl", 1)
    _write_trace(own / "frost-trace.jsonl", 3)
    settings = {"frost_recorder": True, "frost_recorder_location": "ram"}
    clock = Clock()
    clock.now = 2
    recorder = fr.FrostRecorder(lambda: fr.placement(settings, runtime, own), clock=clock)

    recorder.observe("WR1", _cold(0.0), REPORT)

    disk = tmp_path / "data" / "diagnostics" / "frost-trace.jsonl"
    ram = fr.ram_dir(runtime) / "frost-trace.jsonl"
    assert _ats(disk) == [1, 3] and _ats(ram) == [2]
    assert fr.placement(settings, runtime, own).traces() == (disk, ram)
    assert fr.placement({"frost_recorder_location": "disk"}, runtime).traces() == (disk,)
    runtime.write_text(json.dumps({"diagnostics": settings}), encoding="utf-8")
    bundle = diagnostics.diagnose_frost_trace({"storage": {"frost_trace_dir": str(own)}}, str(runtime))
    assert [json.loads(line)["at"] for line in bundle.splitlines()] == [1, 2, 3]

    settings["frost_recorder_location"] = "disk"
    recorder.observe("WR1", _cold(0.0), REPORT)

    assert _ats(disk) == [1, 2, 3] and not ram.exists()

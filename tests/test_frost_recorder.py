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
    return fr.FrostRecorder(tmp_path / "frost-trace.jsonl", clock=clock, **kwargs), clock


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
    recorder = fr.FrostRecorder(blocked, clock=Clock())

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

    recorder = fr.build(tmp_path / "frost-trace.jsonl", devices, enabled=enabled)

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

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The config shapes releases before v0.11.0 read are rewritten once, then never read.

A top-level ``shelly`` block (config schema 1) and the connection keys an MQTT
grid meter kept beside ``grid_meter.mqtt`` were read at every load. v0.11.0
rewrites them at the EMS's first start behind the auto-upgrade's backup, and
every reader after that knows only ``grid_meter`` and ``grid_meter.mqtt``.
"""

import json
import logging
import shutil
from pathlib import Path

import pytest

import ems.config as cfg

pytestmark = [pytest.mark.unit, pytest.mark.config]

ROOT = Path(__file__).resolve().parents[1]


def test_a_shelly_block_becomes_the_grid_meter_it_named_and_goes():
    rewritten, lines = cfg.rewrite_retired_config_shapes({"shelly": {"ip": " 192.168.1.50 "}, "devices": []})

    assert rewritten == {"grid_meter": {"type": "shelly", "ip": "192.168.1.50"}, "devices": []}
    assert lines == ['shelly.ip -> grid_meter.ip ("192.168.1.50")', "shelly removed"]


def test_a_shelly_block_beside_a_grid_meter_only_goes():
    rewritten, lines = cfg.rewrite_retired_config_shapes(
        {"shelly": {"ip": "192.168.1.50"}, "grid_meter": {"type": "ecotracker", "ip": "192.168.1.60"}}
    )

    assert rewritten == {"grid_meter": {"type": "ecotracker", "ip": "192.168.1.60"}}
    assert lines == ["shelly removed"]


@pytest.mark.parametrize("meter_type", ["mqtt", "zendure_smartmeter_d0"])
def test_the_flat_keys_of_an_mqtt_grid_meter_move_into_its_block_and_the_block_wins(meter_type):
    rewritten, lines = cfg.rewrite_retired_config_shapes(
        {"grid_meter": {"type": meter_type, "host": "10.0.0.5", "port": 1883, "topic": "meter/power", "mqtt": {"port": 8883}}}
    )

    assert rewritten["grid_meter"] == {"type": meter_type, "mqtt": {"port": 8883, "host": "10.0.0.5", "topic": "meter/power"}}
    assert "grid_meter.port removed; grid_meter.mqtt.port kept" in lines
    assert "grid_meter.host -> grid_meter.mqtt.host" in lines


def test_a_meter_that_is_not_read_over_mqtt_keeps_its_own_host_and_port():
    config = {"grid_meter": {"type": "dsmr_p1_tcp", "ip": "10.0.0.7", "port": 2000}}

    assert cfg.rewrite_retired_config_shapes(config) == (config, [])


def test_readers_know_only_the_current_shapes_and_the_projection_runs_the_one_rewrite():
    """The rewrite is the one place that knows the old shapes; the projection every reader uses runs it."""

    assert cfg.grid_meter_mqtt_settings({"type": "mqtt", "host": "10.0.0.5", "mqtt": {"topic": "t"}}) == {"topic": "t"}
    projected = cfg.apply_runtime_config_defaults({"shelly": {"ip": "10.0.0.9"}})
    assert projected["grid_meter"] == {"type": "shelly", "ip": "10.0.0.9"} and "shelly" not in projected
    assert not hasattr(cfg, "SHELLY_IP")


def _startup(tmp_path, values):
    shutil.copy(ROOT / "config" / "config.template.json", tmp_path / "config.template.json")
    path = tmp_path / "config.json"
    path.write_text(json.dumps(values))
    messages, backups = [], []

    def backup(raw, config_path, base_dir):
        backups.append(raw)
        return str(tmp_path / "backup.tar.gz")

    raw = cfg.perform_startup_config_upgrade(
        json.loads(path.read_text()),
        str(path),
        str(tmp_path),
        backup_factory=backup,
        emit_message=lambda level, message: messages.append((level, message)),
    )
    return raw, path, messages, backups


def test_the_first_start_writes_the_rewrite_behind_a_backup_and_says_so(tmp_path):
    old = {"config_schema_version": 3, "shelly": {"ip": "192.168.1.50"}, "devices": []}

    raw, path, messages, backups = _startup(tmp_path, old)

    saved = json.loads(path.read_text())
    assert "shelly" not in saved and saved["grid_meter"] == {"type": "shelly", "ip": "192.168.1.50"}
    assert raw["grid_meter"] == saved["grid_meter"]
    assert backups and backups[0]["shelly"] == {"ip": "192.168.1.50"}
    assert any(level == logging.WARNING and "shelly removed" in message for level, message in messages)

    again, _path, messages_again, backups_again = _startup(tmp_path, saved)
    assert again["grid_meter"] == saved["grid_meter"]
    assert not any("Config shapes" in message for _level, message in messages_again)


def test_a_start_that_writes_nothing_still_runs_the_current_shape(tmp_path, monkeypatch):
    """A dry run or a config it may not write keeps the file, and the EMS reads the rewrite in memory."""

    path = tmp_path / "config.json"
    path.write_text(json.dumps({"config_schema_version": 3, "shelly": {"ip": "192.168.1.50"}, "devices": []}))
    monkeypatch.setattr(cfg, "_start_may_refresh_defaults", lambda args, raw: False)
    for name in ("LOADED_DEVICES", "SETTINGS_READ_AT", "START_MAY_MOVE_OPERATING_VALUES", "START_MAY_MOVE_RUNTIME_STATE", "STARTED_RAW_CONFIG", "ARGS"):
        monkeypatch.setattr(cfg, name, getattr(cfg, name))

    class Args:
        config = str(path)
        simulate = replay = self_test = dry_run = preflight = False

    loaded = cfg.load_config(Args(), base_dir=str(tmp_path))

    assert loaded["grid_meter"]["ip"] == "192.168.1.50"
    assert "shelly" in json.loads(path.read_text())


def _live_args(path):
    class Args:
        config = str(path)
        simulate = replay = self_test = dry_run = preflight = False

    return Args()


def _isolated(monkeypatch):
    for name in ("LOADED_DEVICES", "SETTINGS_READ_AT", "START_MAY_MOVE_OPERATING_VALUES", "START_MAY_MOVE_RUNTIME_STATE", "STARTED_RAW_CONFIG", "ARGS"):
        monkeypatch.setattr(cfg, name, getattr(cfg, name))


def test_a_live_start_of_an_old_shape_is_no_safe_mode_and_writes_the_rewrite(tmp_path, monkeypatch):
    """The start gate reads the config as the EMS runs it, so the old shape is no placeholder."""

    _isolated(monkeypatch)
    (tmp_path / "config").mkdir()
    shutil.copy(ROOT / "config" / "config.template.json", tmp_path / "config" / "config.template.json")
    path = tmp_path / "config" / "config.json"
    path.write_text(json.dumps({
        "config_schema_version": 3,
        "system": {"dry_run": False, "simulation_mode": False, "allow_hardware_writes": True},
        "shelly": {"ip": "192.0.2.50"},
        "devices": [{"name": "WR1", "ip": "192.0.2.10", "sn": "ABC123"}],
    }))

    assert "grid_meter.ip" not in cfg.stored_config_placeholder_paths(json.loads(path.read_text()))
    loaded = cfg.load_config(_live_args(path), base_dir=str(tmp_path))

    saved = json.loads(path.read_text())
    assert "shelly" not in saved
    assert saved["grid_meter"] == {"type": "shelly", "ip": "192.0.2.50"}
    assert loaded["grid_meter"]["ip"] == "192.0.2.50"


def test_readers_outside_the_ems_read_an_unwritten_old_shape_as_today(tmp_path):
    """Until the EMS has written the rewrite, the broker ACL, Maintenance and diagnose read it as the EMS runs it."""

    from admin.mqtt_broker import grid_meter_topic
    from ems import diagnostics

    flat = {"grid_meter": {"type": "mqtt", "host": "127.0.0.1", "port": 1883, "topic": "meter/power", "payload_format": "number"}}

    assert grid_meter_topic(flat, port=1883, host_addresses=("127.0.0.1",)) == "meter/power"
    checks = []
    diagnostics.diagnose_grid_meter_config(checks, flat)
    assert not [check for check in checks if check.get("code") == "grid_meter_mqtt_host_missing"]


def _rewrite_at_start(tmp_path, path, raw):
    messages = []
    written = cfg.rewrite_startup_config_shapes(
        raw, str(path), str(tmp_path), backup=False, backup_factory=None,
        emit_message=lambda level, message: messages.append((level, message)),
    )
    return written, messages


def test_a_config_changed_while_the_ems_started_is_left_for_the_next_start(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"shelly": {"ip": "192.0.2.50"}, "devices": [{"name": "edited"}]}))

    written, messages = _rewrite_at_start(tmp_path, path, {"shelly": {"ip": "192.0.2.50"}, "devices": []})

    assert written == {"shelly": {"ip": "192.0.2.50"}, "devices": []}
    assert json.loads(path.read_text())["devices"] == [{"name": "edited"}]
    assert any("changed while the EMS started" in message for _level, message in messages)


def test_a_config_the_ems_may_not_write_keeps_its_shape_on_disk(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    raw = {"shelly": {"ip": "192.0.2.50"}, "devices": []}
    path.write_text(json.dumps(raw))
    monkeypatch.setattr(cfg, "_config_writable", lambda config_path: False)

    written, messages = _rewrite_at_start(tmp_path, path, raw)

    assert written == raw and json.loads(path.read_text()) == raw
    assert any(level == logging.INFO and "not writable" in message for level, message in messages)


def test_emsctl_tests_an_unwritten_old_grid_meter_shape_as_the_ems_runs_it(monkeypatch, tmp_path):
    """``emsctl grid-meter test`` reads the meter as the EMS does; config upgrade still reads the file as it is."""

    import argparse

    import emsctl
    from ems import clients

    seen = {}

    def capture(grid_meter, session, **kwargs):
        seen.update(grid_meter)
        raise RuntimeError("captured")

    monkeypatch.setattr(clients, "create_grid_meter_client", capture)
    config = {"grid_meter": {"type": "mqtt", "host": "10.0.0.5", "topic": "meter/power"}}

    emsctl.handle_grid_meter_command(argparse.Namespace(action="test", duration=1, interval=0, runtime_state=str(tmp_path / "runtime-state.json")), config)

    assert seen["mqtt"]["host"] == "10.0.0.5" and seen["mqtt"]["topic"] == "meter/power"
    assert "host" not in seen

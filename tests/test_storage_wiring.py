# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Every writer and reader of a write target takes the path ``storage`` names (docs/technical/storage.md).

The running EMS writes its live files to the live directory, warns at its
start for a target that must survive a reboot but is written to RAM, and at
a live start removes the live files an older release wrote elsewhere.
``emsctl diagnose``, the Admin console and the built-in broker read the live
files there, and an older EMS's beside the runtime state while those are the
only ones.
"""

import json
import logging
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from admin import ems_device_states, zendure_mqtt_runtime_status
from ems import config as cfg
from ems import diagnostics, frost_recorder, paths, storage
from ems.zendure_mqtt import builtin_broker
from tests.test_stop_signal_unwinds import entry_module

pytestmark = [pytest.mark.integration, pytest.mark.config]

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def ems_globals(monkeypatch, tmp_path):
    def load(config, winter=None):
        monkeypatch.setattr(cfg, "CONFIG", config)
        monkeypatch.setattr(cfg, "BASE_DIR", str(tmp_path))
        monkeypatch.setattr(cfg, "RUNTIME_STATE_PATH", storage.configured(config, "runtime_state_path"))
        monkeypatch.setattr(cfg, "DIAGNOSTICS_CONFIG", cfg.normalize_diagnostics_config(config.get("diagnostics")))
        return cfg.storage_paths(SimpleNamespace(data={"diagnostics": winter or {}}))

    return load


def test_the_running_ems_runs_every_path_storage_names(ems_globals, tmp_path):
    targets = ems_globals({"storage": {
        "live_dir": "/run/ems",
        "runtime_state_path": "state/rt.json",
        "history_database_path": "/mnt/usb/h.sqlite",
        "state_database_path": "state/s.sqlite",
        "frost_trace_dir": "usb/frost",
    }}, {"frost_recorder": True, "frost_recorder_location": "path"})

    assert targets == {
        "live_dir": "/run/ems",
        "runtime_state_path": str(tmp_path / "state" / "rt.json"),
        "history_database_path": "/mnt/usb/h.sqlite",
        "state_database_path": str(tmp_path / "state" / "s.sqlite"),
        "frost_trace_dir": str(tmp_path / "usb" / "frost"),
    }
    assert cfg.dashboard_database_path() == "/mnt/usb/h.sqlite"
    assert cfg.battery_full_charge_state_database_path() == str(tmp_path / "state" / "s.sqlite")


def test_without_a_storage_section_the_live_files_go_to_live_beside_the_runtime_state(ems_globals, tmp_path):
    targets = ems_globals({})

    assert targets["live_dir"] == str(tmp_path / "data" / "live")
    assert targets["runtime_state_path"] == str(tmp_path / "data" / "runtime-state.json")
    assert targets["frost_trace_dir"] == str(frost_recorder.ram_dir(tmp_path / "data" / "runtime-state.json"))


@pytest.mark.parametrize(
    ("winter", "expected"),
    [
        ({}, "ram"),
        ({"frost_recorder": True, "frost_recorder_location": "path"}, "data/diagnostics"),
        ({"frost_recorder": "on", "frost_recorder_location": "disk"}, "data/diagnostics"),
        ({"frost_recorder": False, "frost_recorder_location": "ram"}, None),
    ],
    ids=["default_ram", "own_path_unnamed", "spelled_switch", "off"],
)
def test_the_frost_trace_target_is_where_the_recorder_writes_and_only_while_it_is_on(ems_globals, tmp_path, winter, expected):
    targets = ems_globals({}, winter)

    ram = str(frost_recorder.ram_dir(tmp_path / "data" / "runtime-state.json"))
    if expected is None:
        assert targets["frost_trace_dir"] is None
    else:
        assert targets["frost_trace_dir"] == (ram if expected == "ram" else str(tmp_path / expected))


def test_every_live_writer_takes_the_live_directory():
    source = (ROOT / "ems-solarflow-api-control.py").read_text(encoding="utf-8")

    assert "paths.resolve_control_status_path(cfg.runtime_state_path(), cfg.live_dir())" in source
    assert "os.path.join(cfg.live_dir(), paths.ZENDURE_MQTT_STATUS_FILENAME)" in source
    assert "paths.resolve_forecast_status_path(cfg.runtime_state_path(), cfg.live_dir())" in source
    assert "resolve_zendure_mqtt_status_path()" not in source
    assert re.search(r"report_storage\(live_start=cfg\.START_MAY_MOVE_RUNTIME_STATE, runtime_state=runtime_state\)", source)


def test_the_live_files_storage_lists_are_the_ones_the_ems_writes_there():
    live = next(target for target in storage.TARGETS if target.key == "live_dir")

    assert set(live.files) == {paths.CONTROL_STATUS_FILENAME, paths.ZENDURE_MQTT_STATUS_FILENAME, paths.FORECAST_STATUS_FILENAME}


@pytest.mark.parametrize("named", [False, True], ids=["default", "storage_names_it"])
def test_every_forecast_reader_finds_the_status_in_the_live_directory(tmp_path, named):
    from dashboard import forecast_api
    from ems.forecast import cli as forecast_cli

    runtime = tmp_path / "state" / "runtime-state.json"
    runtime.parent.mkdir()
    config = {"forecast": {"enabled": True, "latitude": 52.5, "longitude": 13.4}}
    if named:
        config["storage"] = {"live_dir": str(tmp_path / "ram")}
    written = paths.resolve_forecast_status_path(runtime, storage.live_dir(config, runtime, tmp_path))
    written.parent.mkdir(parents=True, exist_ok=True)
    written.write_text(json.dumps({"state": "ok", "snapshot": {"zone": "Europe/Berlin", "issued_at": 1781506800}}), encoding="utf-8")
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    checks = []
    printed = []

    diagnostics.diagnose_forecast(checks, config, str(runtime), now=1781506800)
    forecast_cli.handle_forecast_command(SimpleNamespace(json=True), str(runtime), config, out=printed.append)

    assert written.parent == (tmp_path / "ram" if named else runtime.parent / "live")
    assert not [check["code"] for check in checks if check["code"].startswith("forecast_status_")]
    assert json.loads(printed[0])["state"] == "ok"
    assert forecast_api.status_payload(str(config_path), str(runtime))["status"]["state"] == "ok"


def test_the_start_warns_for_a_target_that_must_survive_a_reboot_on_ram(ems_globals, monkeypatch, tmp_path, caplog):
    ems_globals({})
    on_ram = str(tmp_path / "data" / "runtime-state.json")
    monkeypatch.setattr(storage, "mount_filesystem", lambda path, mountinfo=None: "tmpfs" if str(path) == on_ram else "ext4")
    module = entry_module()

    with caplog.at_level(logging.INFO):
        module.report_storage(live_start=False)

    messages = [record.getMessage() for record in caplog.records]
    warned = [message for message in messages if "event=storage_volatile" in message]
    assert len(warned) == 1
    assert "target=runtime_state_path" in warned[0] and "filesystem=tmpfs" in warned[0]
    assert "the operating values" in warned[0]
    assert any("event=storage_paths" in message for message in messages)
    assert any("event=memory_status" in message for message in messages)


def test_only_a_live_start_removes_the_live_files_an_older_release_wrote(ems_globals, monkeypatch, tmp_path):
    ems_globals({})
    monkeypatch.setattr(paths, "resolve_data_dir", lambda explicit_path=None, *, base_dir=None: tmp_path / "data")
    data = tmp_path / "data"
    data.mkdir()
    (data / "control-status.json").write_text(json.dumps({"schema_version": 1, "written_at": "2026-01-01T00:00:00Z"}))
    (data / "zendure-mqtt-status.json").write_text(json.dumps({"written_at": 1, "status": {}}))
    module = entry_module()

    module.report_storage(live_start=False)
    assert (data / "control-status.json").exists()

    module.report_storage(live_start=True)
    assert not (data / "control-status.json").exists()
    assert not (data / "zendure-mqtt-status.json").exists()


def test_a_live_start_removes_the_snapshot_a_release_before_v0_11_left_in_the_installation_root(ems_globals, monkeypatch, tmp_path):
    ems_globals({})
    monkeypatch.setattr(paths, "resolve_data_dir", lambda explicit_path=None, *, base_dir=None: tmp_path / "data")
    (tmp_path / "data").mkdir()
    (tmp_path / "control-status.json").write_text(json.dumps({"schema_version": 1, "written_at": "2026-01-01T00:00:00Z"}))

    entry_module().report_storage(live_start=True)

    assert not (tmp_path / "control-status.json").exists()


def _snapshot(directory):
    from tests._emsctl_test_helpers import write_live_control_status

    write_live_control_status(directory)
    return paths.resolve_control_status_path(directory / "runtime-state.json")


def test_diagnose_reads_the_snapshot_from_the_live_directory_storage_names(tmp_path):
    written = _snapshot(tmp_path)
    ram = tmp_path / "ram"
    ram.mkdir()
    written.rename(ram / "control-status.json")
    config = {"storage": {"live_dir": str(ram)}}

    live = diagnostics.diagnose_live_snapshot(
        str(tmp_path / "runtime-state.json"), live_dir=diagnostics.diagnose_live_dir(config, str(tmp_path / "runtime-state.json"))
    )
    report = diagnostics.diagnose_control_report(config, str(tmp_path / "runtime-state.json"))

    assert live["path"] == str(ram / "control-status.json")
    assert live["status"] == "fresh"
    assert report["runtime_state"]["snapshot_status"] == "fresh"


def test_diagnose_reads_an_older_ems_s_snapshot_beside_the_runtime_state_while_it_is_the_only_one(tmp_path):
    written = _snapshot(tmp_path)
    written.rename(tmp_path / "control-status.json")

    live = diagnostics.diagnose_live_snapshot(str(tmp_path / "runtime-state.json"))

    assert live["path"] == str(tmp_path / "control-status.json")
    assert live["status"] == "fresh"


def test_diagnose_names_a_target_on_ram_and_where_every_target_goes(monkeypatch, tmp_path):
    runtime = str(tmp_path / "runtime-state.json")
    monkeypatch.setattr(storage, "mount_filesystem", lambda path, mountinfo=None: "tmpfs" if "live" in str(path) or str(path) == runtime else "zfs")
    checks = []

    diagnostics.diagnose_storage(checks, {}, runtime)

    by_target = {check["details"]["target"]: check for check in checks if check["code"] in ("storage_target", "storage_volatile")}
    assert [check["code"] for check in checks if "target" not in check["details"]][:1] == ["memory"]
    assert by_target["live_dir"]["level"] == "ok"
    assert by_target["runtime_state_path"]["level"] == "warning"
    assert by_target["runtime_state_path"]["code"] == "storage_volatile"
    assert "a reboot loses the operating values" in by_target["runtime_state_path"]["message"]
    assert by_target["history_database_path"]["level"] == "ok"
    assert by_target["history_database_path"]["details"]["filesystem"] == "zfs"


def _admin_context(tmp_path, config):
    (tmp_path / "config").mkdir(exist_ok=True)
    config_path = tmp_path / "config" / "config.json"
    config_path.write_text(json.dumps(config))
    return SimpleNamespace(
        install_root=tmp_path,
        config_path=config_path,
        config_exists=True,
        data_dir=tmp_path / "data",
    )


def test_the_admin_reads_the_snapshot_where_the_installed_config_puts_it(tmp_path):
    context = _admin_context(tmp_path, {"storage": {"live_dir": "/run/ems"}})

    assert ems_device_states.control_status_path(context, {"storage": {"live_dir": "/run/ems"}}) == Path(
        "/run/ems/control-status.json"
    )
    assert ems_device_states.control_status_path(context, {}) == tmp_path / "data" / "live" / "control-status.json"


def test_the_admin_reads_an_older_ems_s_snapshot_while_it_is_the_only_one(tmp_path):
    context = _admin_context(tmp_path, {})
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "control-status.json").write_text("{}")

    assert ems_device_states.readable_control_status_path(context, {}) == tmp_path / "data" / "control-status.json"


def _mqtt_status(directory):
    directory.mkdir(parents=True, exist_ok=True)
    payload = {"written_at": 4_000_000_000, "status": {"brokers": [{"source": "zendure_cloud_mqtt", "connected": True}]}}
    (directory / paths.ZENDURE_MQTT_STATUS_FILENAME).write_text(json.dumps(payload))


def test_the_admin_and_the_broker_read_the_mqtt_status_from_the_live_directory(tmp_path):
    context = _admin_context(tmp_path, {"storage": {"live_dir": "ram"}})
    _mqtt_status(tmp_path / "ram")

    status, reason = zendure_mqtt_runtime_status._read_live_status(context, now=4_000_000_000)
    path = builtin_broker.ems_status_path({"storage": {"live_dir": "ram"}}, tmp_path / "data")

    assert reason is None and status is not None
    assert path == tmp_path / "ram" / paths.ZENDURE_MQTT_STATUS_FILENAME


def test_the_broker_reads_an_older_ems_s_mqtt_status_in_the_data_directory(tmp_path):
    _mqtt_status(tmp_path / "data")

    assert builtin_broker.ems_status_path({}, tmp_path / "data") == tmp_path / "data" / paths.ZENDURE_MQTT_STATUS_FILENAME
    _mqtt_status(tmp_path / "data" / "live")
    assert builtin_broker.ems_status_path({}, tmp_path / "data") == tmp_path / "data" / "live" / paths.ZENDURE_MQTT_STATUS_FILENAME


def test_the_ems_start_runs_the_runtime_state_path_storage_names(tmp_path):
    config = cfg.default_runtime_config()
    config["config_upgrade"] = {"on_startup": "disabled"}
    config["storage"]["runtime_state_path"] = "state/rt.json"
    config["storage"]["live_dir"] = "ram"
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config))
    args = SimpleNamespace(config=str(path), dry_run=False, simulate=False, replay=None, self_test=False)
    snapshot = {name: getattr(cfg, name) for name in dir(cfg) if name.isupper()}
    try:
        cfg.initialize(args, str(tmp_path))
        targets = cfg.storage_paths()
    finally:
        for name, value in snapshot.items():
            setattr(cfg, name, value)

    assert targets["runtime_state_path"] == str(tmp_path / "state" / "rt.json")
    assert targets["live_dir"] == str(tmp_path / "ram")
    assert set(targets) == set(storage.TARGET)


def test_a_failing_storage_check_never_stops_the_start_or_diagnose(ems_globals, monkeypatch, caplog, tmp_path):
    ems_globals({})

    def broken(*args, **kwargs):
        raise UnicodeDecodeError("utf-8", b"\xe4", 0, 1, "invalid start byte")

    monkeypatch.setattr(storage, "ram_findings", broken)
    module = entry_module()
    checks = []

    with caplog.at_level(logging.WARNING):
        module.report_storage(live_start=False)
    diagnostics.diagnose_storage(checks, {}, str(tmp_path / "runtime-state.json"))

    assert any("event=storage_report_failed" in record.getMessage() for record in caplog.records)
    assert [check["code"] for check in checks][-1] == "storage_unreadable"


def test_the_dashboard_history_is_left_out_while_the_dashboard_is_off(ems_globals, monkeypatch, caplog, tmp_path):
    ems_globals({"dashboard": {"enabled": False}})
    monkeypatch.setattr(storage, "mount_filesystem", lambda path, mountinfo=None: "tmpfs")
    module = entry_module()
    checks = []

    with caplog.at_level(logging.WARNING):
        module.report_storage(live_start=False)
    diagnostics.diagnose_storage(checks, {"dashboard": {"enabled": False}}, str(tmp_path / "runtime-state.json"))

    warned = " ".join(record.getMessage() for record in caplog.records if "event=storage_volatile" in record.getMessage())
    assert "target=history_database_path" not in warned and "target=runtime_state_path" in warned
    assert "history_database_path" not in [check["details"].get("target") for check in checks]


def _write_snapshot(directory, devices):
    from ems.control_status import CONTROL_STATUS_SCHEMA_VERSION
    import time

    directory.mkdir(parents=True, exist_ok=True)
    (directory / "control-status.json").write_text(json.dumps({
        "schema_version": CONTROL_STATUS_SCHEMA_VERSION,
        "written_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "loop_interval_s": 5,
        "devices": devices,
    }))


def test_emsctl_status_reads_the_device_settings_from_the_live_directory_the_config_names(tmp_path, capsys):
    import emsctl
    from tests._emsctl_test_helpers import write_config

    write_config(tmp_path / "config.json")
    config = json.loads((tmp_path / "config.json").read_text())
    config["storage"] = {"live_dir": str(tmp_path / "ram")}
    (tmp_path / "config.json").write_text(json.dumps(config))
    settings = {"light": {"offered": True, "reported": "on", "desired": "off"}}
    _write_snapshot(tmp_path / "ram", {"WR1": {"settings": settings}})
    argv = ["--config", str(tmp_path / "config.json"), "--runtime-state", str(tmp_path / "runtime-state.json")]

    assert emsctl.main([*argv, "status"]) == 0

    assert json.loads(capsys.readouterr().out)["device_settings"] == {"WR1": settings}


def test_emsctl_schedule_reads_the_running_ems_from_the_live_directory_the_config_names(tmp_path, monkeypatch):
    import emsctl

    seen = {}
    monkeypatch.setattr(emsctl.schedule_cli, "handle_schedule_command", lambda args, **kwargs: seen.update(kwargs) or 0)
    monkeypatch.setattr(emsctl.schedule_cli, "zone_of_running_ems", lambda reported: (reported is not None, None))
    _write_snapshot(tmp_path / "ram", {})
    args = SimpleNamespace(runtime_state=str(tmp_path / "runtime-state.json"), schedule_command="status")

    emsctl.handle_schedule_command(args, {"storage": {"live_dir": str(tmp_path / "ram")}})

    assert seen["control_status"] is not None


def test_a_config_backup_and_a_restore_take_the_runtime_state_storage_names(tmp_path):
    from dashboard import maintenance
    from ems import backup

    config = {"storage": {"runtime_state_path": "state/rt.json"}}
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "rt.json").write_text("{}")

    included, _skipped = backup.collect_config_backup_files(config, base_dir=str(tmp_path))
    named = maintenance._config_restore_paths(config, base_dir=str(tmp_path))
    unnamed = maintenance._config_restore_paths({}, base_dir=str(tmp_path))

    assert str(tmp_path / "state" / "rt.json") in [item["abs_path"] for item in included]
    assert paths.RUNTIME_STATE_PATH_BEFORE_V0_11 not in named
    assert paths.RUNTIME_STATE_PATH_BEFORE_V0_11 in unnamed


def test_the_runtime_state_the_admin_reads_is_the_one_storage_names(tmp_path):
    from ems.runtime_state import runtime_state_path_under

    assert runtime_state_path_under(tmp_path, {"storage": {"runtime_state_path": "state/rt.json"}}) == str(
        tmp_path / "state" / "rt.json"
    )


def test_the_broker_finds_the_installation_from_the_config_directory(tmp_path):
    config = {"storage": {"runtime_state_path": "var/ems/runtime-state.json"}}
    _mqtt_status(tmp_path / "var" / "ems" / "live")

    path = builtin_broker.ems_status_path(config, tmp_path / "var" / "ems", tmp_path)
    causes = builtin_broker.second_source_causes(
        tmp_path / "var" / "ems", now=4_000_000_000, config=config, install_root=tmp_path
    )

    assert path == tmp_path / "var" / "ems" / "live" / paths.ZENDURE_MQTT_STATUS_FILENAME
    assert causes == []
    assert builtin_broker._install_root(tmp_path / "config") == str(tmp_path)


def test_install_diagnosis_reports_the_storage_and_its_warnings(monkeypatch, tmp_path):
    from tests._emsctl_test_helpers import diagnose_args, write_config

    write_config(tmp_path / "config.json")
    monkeypatch.setattr(storage, "mount_filesystem", lambda path, mountinfo=None: "tmpfs" if "runtime-state" in str(path) else "ext4")

    report = diagnostics.run_install_diagnosis(diagnose_args(tmp_path))

    data = next(section for section in report["diagnosis"]["sections"] if section["id"] == "data")
    assert any("Runtime state is written to RAM (tmpfs)" in warning for warning in data["warnings"])


def test_the_upgrade_dry_run_lists_every_move_into_the_storage_section(tmp_path, capsys):
    import emsctl
    from tests._emsctl_test_helpers import write_config

    write_config(tmp_path / "config.json")
    config = json.loads((tmp_path / "config.json").read_text())
    config["dashboard"] = {"database_path": "/mnt/usb/h.sqlite"}
    (tmp_path / "config.json").write_text(json.dumps(config))
    before = (tmp_path / "config.json").read_bytes()

    code = emsctl.main(["--config", str(tmp_path / "config.json"), "config", "upgrade", "--dry-run"])

    out = capsys.readouterr().out
    assert code == 0
    assert "Move into the storage section" in out
    assert 'dashboard.database_path -> storage.history_database_path ("/mnt/usb/h.sqlite")' in out
    assert "storage.history_database_path = " not in out
    assert (tmp_path / "config.json").read_bytes() == before


def _broker_install(tmp_path, status):
    config = {"storage": {"runtime_state_path": "var/ems/runtime-state.json"}}
    (tmp_path / "config" / "mqtt").mkdir(parents=True)
    Path(builtin_broker.broker_settings_path(tmp_path / "config")).write_text(json.dumps({"enabled": True}))
    live = tmp_path / "var" / "ems" / "live"
    live.mkdir(parents=True)
    (live / paths.ZENDURE_MQTT_STATUS_FILENAME).write_text(json.dumps({"written_at": 4_000_000_000, "status": status}))
    return config


def test_the_broker_view_finds_the_ems_status_of_a_runtime_state_kept_elsewhere(tmp_path):
    config = _broker_install(tmp_path, {"brokers": [{"broker_ref": builtin_broker.BUILTIN_PROFILE_REF, "connected": True}]})

    view = builtin_broker.builtin_broker_view(config, tmp_path / "config", tmp_path / "var" / "ems", now=4_000_000_000)

    assert view["state"] == "connected"


def test_the_broker_diagnosis_finds_a_second_source_of_a_runtime_state_kept_elsewhere(tmp_path):
    second = {"device_id": "meter-1", "read_from": "builtin", "also_on": "cloud"}
    config = _broker_install(tmp_path, {"second_sources": [second]})

    causes = builtin_broker.builtin_broker_root_causes(config, tmp_path / "config", tmp_path / "var" / "ems", now=4_000_000_000)

    assert "external_device_second_source" in [cause["code"] for cause in causes]


def test_a_backup_whose_config_names_its_runtime_state_keeps_its_names(tmp_path):
    import io
    import tarfile

    from ems import backup

    def archive(config):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as tar:
            raw = json.dumps(config).encode()
            info = tarfile.TarInfo("config.json")
            info.size = len(raw)
            tar.addfile(info, io.BytesIO(raw))
        buffer.seek(0)
        return tarfile.open(fileobj=buffer, mode="r")

    manifest = {"files": [{"kind": "config", "path": "config.json"}]}

    assert backup._runtime_state_targets(archive({"storage": {"runtime_state_path": "state/rt.json"}}), manifest, str(tmp_path)) == {}
    assert backup._runtime_state_targets(archive({}), manifest, str(tmp_path)) != {}


def test_the_config_checks_read_the_runtime_state_path_from_storage(tmp_path):
    checks = []
    diagnostics.diagnose_config_plausibility(checks, None, {"storage": {"runtime_state_path": "\x00"}, "system": {}})

    assert "runtime_state_path_invalid" in [check["code"] for check in checks]


def test_install_diagnosis_checks_the_history_path_storage_names(tmp_path):
    from tests._emsctl_test_helpers import diagnose_args

    args = diagnose_args(tmp_path)
    config = json.loads((tmp_path / "config.json").read_text())
    config["storage"] = {"history_database_path": str(tmp_path / "nowhere" / "h.sqlite")}
    (tmp_path / "config.json").write_text(json.dumps(config))

    report = diagnostics.run_install_diagnosis(args)

    text = json.dumps(report["diagnosis"]["sections"])
    assert "nowhere" in text


def _broker_install_with_config_elsewhere(tmp_path, status):
    config = _broker_install(tmp_path, status)
    elsewhere = tmp_path / "etc" / "ems"
    (elsewhere / "mqtt").mkdir(parents=True)
    Path(builtin_broker.broker_settings_path(elsewhere)).write_text(json.dumps({"enabled": True}))
    return config, elsewhere


def test_the_broker_view_reads_the_ems_status_where_the_ems_installation_writes_it(tmp_path):
    connected = {"brokers": [{"broker_ref": builtin_broker.BUILTIN_PROFILE_REF, "connected": True}]}
    config, elsewhere = _broker_install_with_config_elsewhere(tmp_path, connected)

    view = builtin_broker.builtin_broker_view(
        config, elsewhere, tmp_path / "var" / "ems", now=4_000_000_000, install_root=tmp_path
    )

    assert view["state"] == "connected"


def test_the_diagnosis_reads_the_broker_status_from_the_ems_installation_not_the_config_s_parent(tmp_path, monkeypatch):
    second = {"device_id": "meter-1", "read_from": "builtin", "also_on": "cloud"}
    config, elsewhere = _broker_install_with_config_elsewhere(tmp_path, {"second_sources": [second]})
    monkeypatch.setattr(diagnostics, "BASE_DIR", tmp_path)
    checks = []

    diagnostics.diagnose_builtin_mqtt(
        checks, config, str(elsewhere / "config.json"), str(tmp_path / "var" / "ems" / "runtime-state.json")
    )

    assert "external_device_second_source" in [check.get("code") for check in checks]


def _forecast_publishing_here():
    return {"forecast": {"publish": {"enabled": True, "broker": builtin_broker.BUILTIN_PROFILE_REF}}}


def _installation_with_config_elsewhere(tmp_path):
    import time

    status = {"brokers": [{"broker_ref": builtin_broker.BUILTIN_PROFILE_REF, "connected": True}]}
    install = tmp_path / "install"
    live = install / "var" / "ems" / "live"
    live.mkdir(parents=True)
    (live / paths.ZENDURE_MQTT_STATUS_FILENAME).write_text(json.dumps({"written_at": time.time(), "status": status}))
    elsewhere = tmp_path / "etc" / "ems"
    (elsewhere / "mqtt").mkdir(parents=True)
    Path(builtin_broker.broker_settings_path(elsewhere)).write_text(json.dumps({"enabled": True}))
    config = {
        "storage": {"runtime_state_path": "var/ems/runtime-state.json"},
        "forecast": {"enabled": True, "latitude": 52.5, "longitude": 13.4},
    }
    (elsewhere / "config.json").write_text(json.dumps(config))
    return install, elsewhere, config


def test_the_broker_counts_the_forecast_by_the_runtime_state_of_the_ems_installation(tmp_path):
    install, elsewhere, config = _installation_with_config_elsewhere(tmp_path)
    (install / "var" / "ems" / "runtime-state.json").write_text(json.dumps(_forecast_publishing_here()))
    Path(builtin_broker.broker_settings_path(elsewhere)).write_text(json.dumps({"enabled": False}))
    data_dir = install / "var" / "ems"

    view = builtin_broker.builtin_broker_view(config, elsewhere, data_dir, install_root=install)
    causes = builtin_broker.builtin_broker_root_causes(config, elsewhere, data_dir, install_root=install)

    assert view["users"] == ["forecast"]
    assert "mqtt_broker_stopped_in_use" in [cause["code"] for cause in causes]


def test_the_broker_counts_the_forecast_by_the_runtime_state_the_caller_names(tmp_path):
    install, elsewhere, config = _installation_with_config_elsewhere(tmp_path)
    runtime = tmp_path / "srv" / "runtime-state.json"
    runtime.parent.mkdir()
    runtime.write_text(json.dumps(_forecast_publishing_here()))

    users = builtin_broker.builtin_profile_users(config, elsewhere, install_root=install, runtime_path=str(runtime))

    assert users == ["forecast"]


def test_the_dashboard_reads_the_broker_where_its_installation_keeps_the_ems_files(tmp_path):
    from dashboard.maintenance import maintenance_status

    install, elsewhere, _config = _installation_with_config_elsewhere(tmp_path)
    (install / "var" / "ems" / "runtime-state.json").write_text(json.dumps(_forecast_publishing_here()))

    broker = maintenance_status(str(elsewhere / "config.json"), str(install))["builtin_mqtt_broker"]

    assert broker["state"] == "connected"
    assert broker["users"] == ["forecast"]


def test_emsctl_status_reads_the_broker_where_its_installation_keeps_the_ems_files(tmp_path, monkeypatch, capsys):
    import emsctl

    install, elsewhere, _config = _installation_with_config_elsewhere(tmp_path)
    runtime = tmp_path / "srv" / "runtime-state.json"
    runtime.parent.mkdir()
    runtime.write_text(json.dumps(_forecast_publishing_here()))
    monkeypatch.setattr(emsctl, "BASE_DIR", install)

    assert emsctl.main(["--config", str(elsewhere / "config.json"), "--runtime-state", str(runtime), "status"]) == 0

    broker = json.loads(capsys.readouterr().out)["builtin_mqtt_broker"]
    assert broker["state"] == "connected"
    assert broker["users"] == ["forecast"]


def test_the_diagnosis_counts_the_forecast_by_the_runtime_state_it_reads(tmp_path, monkeypatch):
    install, elsewhere, config = _installation_with_config_elsewhere(tmp_path)
    runtime = tmp_path / "srv" / "runtime-state.json"
    runtime.parent.mkdir()
    runtime.write_text(json.dumps(_forecast_publishing_here()))
    Path(builtin_broker.broker_settings_path(elsewhere)).write_text(json.dumps({"enabled": False}))
    monkeypatch.setattr(diagnostics, "BASE_DIR", install)
    checks = []

    result = diagnostics.diagnose_builtin_mqtt(checks, config, str(elsewhere / "config.json"), str(runtime))

    assert result["profile_users"] == ["forecast"]
    assert "mqtt_broker_stopped_in_use" in [cause["code"] for cause in result["root_causes"]]
    assert "mqtt_broker_stopped_in_use" in [check.get("code") for check in checks]


def test_the_frost_recorder_follows_the_winter_settings_and_is_left_out_of_simulation_and_replay():
    source = (ROOT / "ems-solarflow-api-control.py").read_text(encoding="utf-8")

    assert "build_frost_recorder(\n        lambda: cfg.frost_placement(runtime_state)," in source
    assert 'enabled=not cfg.SIMULATION_MODE and not getattr(args, "replay", None),' in source
    assert "frost_recorder=frost_recorder," in source


def test_the_frost_trace_storage_lists_the_files_the_recorder_writes():
    trace = storage.TARGET["frost_trace_dir"]
    state = storage.TARGET["runtime_state_path"]

    assert set(trace.files) == {frost_recorder.TRACE_FILENAME, frost_recorder.older_path(frost_recorder.TRACE_FILENAME).name}
    assert trace.kind == storage.TRACE and "frost trace" in trace.loss
    assert not set(trace.files) & set(state.files) and "frost" not in state.loss

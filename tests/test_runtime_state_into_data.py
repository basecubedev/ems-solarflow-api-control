# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A config without ``system.runtime_state_path`` keeps its runtime state in ``data/``.

A release before v0.11.0 kept it as ``runtime-state.json`` beside the
installation. Until a live start has moved it, every reader takes that file,
so no writer starts a second one; the start moves it with what lives beside
it and keeps the old files as a backup.
"""

import json
import os
from types import SimpleNamespace

import pytest

from ems import backup
from ems import config as cfg
from ems import paths
from ems import runtime_state

pytestmark = [pytest.mark.unit, pytest.mark.config]

LEGACY = "runtime-state.json"
DATA = os.path.join("data", "runtime-state.json")


def _write(root, relative, payload):
    path = os.path.join(root, relative)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle)
    return path


def _read(root, relative):
    with open(os.path.join(root, relative), encoding="utf-8") as handle:
        return json.load(handle)


def test_the_template_and_a_config_without_the_setting_name_the_same_file():
    assert paths.RUNTIME_STATE_PATH_WITHOUT_SETTING == cfg.STORAGE_DEFAULTS["runtime_state_path"] == "data/runtime-state.json"
    assert cfg.MISSING_KEY_STORAGE_DEFAULTS["runtime_state_path"] is None


@pytest.mark.parametrize(
    "present, expected",
    [
        ((), "data/runtime-state.json"),
        ((LEGACY,), "runtime-state.json"),
        ((LEGACY, DATA), "data/runtime-state.json"),
        ((DATA,), "data/runtime-state.json"),
    ],
)
def test_a_config_without_the_setting_reads_data_unless_only_an_earlier_release_s_file_is_there(tmp_path, present, expected):
    for relative in present:
        _write(str(tmp_path), relative, {"system": {}})

    assert paths.runtime_state_setting({}, str(tmp_path)) == expected
    assert paths.runtime_state_setting({"runtime_state_path": None}, str(tmp_path)) == expected
    assert runtime_state.runtime_state_path_under(tmp_path, {"system": {}}) == os.path.join(str(tmp_path), expected)


def test_a_config_that_names_its_runtime_state_keeps_it_wherever_it_is(tmp_path):
    _write(str(tmp_path), LEGACY, {})

    assert paths.runtime_state_setting({"runtime_state_path": "state/rt.json"}, str(tmp_path)) == "state/rt.json"
    assert runtime_state.runtime_state_path_under(tmp_path, {"system": {"runtime_state_path": "/x/rt.json"}}) == "/x/rt.json"


def test_every_reader_follows_the_same_file(tmp_path, monkeypatch):
    _write(str(tmp_path), LEGACY, {})
    monkeypatch.setattr(paths, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(cfg, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(cfg, "RUNTIME_STATE_PATH", None)
    legacy = os.path.join(str(tmp_path), LEGACY)

    assert paths.resolve_runtime_path(SimpleNamespace(runtime_state=None), {"system": {}}) == legacy
    assert cfg.runtime_state_path() == legacy
    included, _skipped = backup.collect_config_backup_files({"system": {}}, base_dir=str(tmp_path))
    assert {item["kind"]: item["abs_path"] for item in included}["runtime_state"] == legacy

    _write(str(tmp_path), DATA, {})
    data = os.path.join(str(tmp_path), DATA)
    assert paths.resolve_runtime_path(SimpleNamespace(runtime_state=None), {"system": {}}) == data
    assert cfg.runtime_state_path() == data


def test_a_live_start_moves_an_earlier_release_s_runtime_state_and_what_lives_beside_it(tmp_path):
    root = str(tmp_path)
    _write(root, LEGACY, {"system": {"enabled": False}})
    _write(root, LEGACY + ".last-good", {"system": {"enabled": False}})
    _write(root, LEGACY + ".reset-requested", {"from": "abc"})
    _write(root, "schedules.json", {"schedules": [{"id": "a"}]})
    _write(root, "pv-input-watch.json", {"WR1": {}})

    moved = runtime_state.move_runtime_state_into_data(root)

    assert moved == os.path.join(root, DATA)
    assert _read(root, DATA) == {"system": {"enabled": False}}
    for name in ("runtime-state.json.last-good", "runtime-state.json.reset-requested", "schedules.json", "pv-input-watch.json"):
        assert os.path.exists(os.path.join(root, "data", name)), name
        assert not os.path.exists(os.path.join(root, name)), name
        assert os.path.exists(os.path.join(root, name + runtime_state.MOVED_TO_DATA_SUFFIX)), name
    assert _read(root, LEGACY + runtime_state.MOVED_TO_DATA_SUFFIX) == {"system": {"enabled": False}}
    assert not os.path.exists(os.path.join(root, LEGACY))
    assert paths.runtime_state_setting({}, root) == "data/runtime-state.json"
    assert runtime_state.move_runtime_state_into_data(root) is None


def test_a_last_good_copy_left_alone_is_read_until_it_moves_and_then_recovered_from(tmp_path):
    root = str(tmp_path)
    _write(root, LEGACY + ".last-good", {"system": {"enabled": False}})

    assert paths.runtime_state_setting({}, root) == "runtime-state.json"
    assert runtime_state.move_runtime_state_into_data(root) == os.path.join(root, DATA)
    assert _read(root, DATA + ".last-good") == {"system": {"enabled": False}}
    assert not os.path.exists(os.path.join(root, DATA))
    assert paths.runtime_state_setting({}, root) == "data/runtime-state.json"
    assert paths.RUNTIME_STATE_LAST_GOOD_SUFFIX == runtime_state.LAST_GOOD_SUFFIX


def test_nothing_moves_when_data_already_holds_a_runtime_state(tmp_path):
    root = str(tmp_path)
    _write(root, LEGACY, {"old": True})
    _write(root, DATA, {"new": True})
    _write(root, "schedules.json", {"schedules": []})

    assert runtime_state.move_runtime_state_into_data(root) is None
    assert _read(root, LEGACY) == {"old": True} and _read(root, DATA) == {"new": True}
    assert os.path.exists(os.path.join(root, "schedules.json"))


def test_nothing_moves_without_an_earlier_release_s_runtime_state(tmp_path):
    root = str(tmp_path)
    _write(root, "schedules.json", {"schedules": []})

    assert runtime_state.move_runtime_state_into_data(root) is None
    assert os.listdir(root) == ["schedules.json"]


def test_a_companion_data_already_holds_stays_and_its_old_copy_is_kept(tmp_path):
    root = str(tmp_path)
    _write(root, LEGACY, {"system": {}})
    _write(root, "schedules.json", {"schedules": [{"id": "old"}]})
    _write(root, os.path.join("data", "schedules.json"), {"schedules": [{"id": "new"}]})

    runtime_state.move_runtime_state_into_data(root)

    assert _read(root, os.path.join("data", "schedules.json")) == {"schedules": [{"id": "new"}]}
    assert _read(root, "schedules.json") == {"schedules": [{"id": "old"}]}


@pytest.mark.parametrize(
    "may_move, own_setting, moves",
    [(True, None, True), (False, None, False), (True, "data/runtime-state.json", False), (True, "runtime-state.json", False)],
)
def test_only_a_live_start_of_a_config_without_the_setting_moves_it(monkeypatch, may_move, own_setting, moves):
    monkeypatch.setattr(cfg, "START_MAY_MOVE_RUNTIME_STATE", may_move)
    monkeypatch.setattr(cfg, "RUNTIME_STATE_PATH", own_setting)

    assert cfg.runtime_state_moves_into_data() is moves


def _legacy_project(root):
    _write(root, "config.json", {"system": {}, "influxdb": {"enabled": False}, "devices": []})
    _write(root, LEGACY, {"system": {"enabled": False}})
    _write(root, "schedules.json", {"schedules": [{"id": "kept"}]})
    return json.loads(open(os.path.join(root, "config.json"), encoding="utf-8").read())


def test_a_backup_taken_before_the_move_restores_into_data_once_it_moved(tmp_path):
    root = str(tmp_path / "proj")
    os.makedirs(root)
    config = _legacy_project(root)
    archive = backup.create_config_backup(
        config, base_dir=root, config_path=os.path.join(root, "config.json"), backup_dir=str(tmp_path / "backups")
    )
    assert {entry["path"] for entry in backup.plan_restore(archive, base_dir=root)["files"]} >= {LEGACY, "schedules.json"}
    runtime_state.move_runtime_state_into_data(root)
    _write(root, DATA, {"system": {"enabled": True}})
    os.remove(os.path.join(root, "data", "schedules.json"))

    backup.restore_backup(archive, base_dir=root, on_conflict="replace")

    assert _read(root, DATA) == {"system": {"enabled": False}}
    assert _read(root, os.path.join("data", "schedules.json")) == {"schedules": [{"id": "kept"}]}
    assert not os.path.exists(os.path.join(root, LEGACY))
    assert not os.path.exists(os.path.join(root, "schedules.json"))


def test_a_backup_taken_before_the_move_restores_beside_the_installation_while_nothing_moved(tmp_path):
    root = str(tmp_path / "proj")
    os.makedirs(root)
    config = _legacy_project(root)
    archive = backup.create_config_backup(
        config, base_dir=root, config_path=os.path.join(root, "config.json"), backup_dir=str(tmp_path / "backups")
    )
    _write(root, LEGACY, {"system": {"enabled": True}})

    backup.restore_backup(archive, base_dir=root, on_conflict="replace")

    assert _read(root, LEGACY) == {"system": {"enabled": False}}
    assert not os.path.exists(os.path.join(root, DATA))


def test_a_writer_that_found_the_old_file_before_the_move_is_refused_and_writes_nothing_back(tmp_path):
    """The interleaving: a writer resolves the file beside the installation, the start moves it, the writer saves."""

    from ems.schedule_store import ScheduleStore, ScheduleStoreError

    root = str(tmp_path)
    _write(root, LEGACY, {"system": {"enabled": False}})
    _write(root, "schedules.json", {"schedules": []})
    state = runtime_state.RuntimeState(os.path.join(root, LEGACY), {"system": {}, "devices": {}})
    state.load_if_changed(force=True)
    schedules = ScheduleStore(os.path.join(root, "schedules.json"))

    runtime_state.move_runtime_state_into_data(root)

    with pytest.raises(ValueError, match="moved into data"):
        state.update_section("system", {"enabled": True})
    with pytest.raises(ScheduleStoreError, match="moved into data"):
        schedules.delete("rule", revision=1)
    assert not os.path.exists(os.path.join(root, LEGACY))
    assert not os.path.exists(os.path.join(root, "schedules.json"))
    assert _read(root, DATA) == {"system": {"enabled": False}}
    assert paths.moved_into_data(os.path.join(root, LEGACY))
    assert not paths.moved_into_data(os.path.join(root, DATA))


def test_the_move_waits_for_the_runtime_state_s_lock_and_moves_nothing_while_another_writer_holds_it(tmp_path):
    from ems.file_io import FileLockTimeout, exclusive_file_lock

    root = str(tmp_path)
    _write(root, LEGACY, {"system": {}})
    _write(root, "schedules.json", {"schedules": []})

    for held in (LEGACY + ".lock", "schedules.json.lock"):
        with exclusive_file_lock(os.path.join(root, held), 1):
            with pytest.raises(FileLockTimeout):
                runtime_state.move_runtime_state_into_data(root, timeout=0.05)
        assert os.path.exists(os.path.join(root, LEGACY)) and not os.path.exists(os.path.join(root, DATA))


def test_a_copy_that_fails_leaves_nothing_in_data_and_every_old_file_in_place(tmp_path, monkeypatch):
    root = str(tmp_path)
    _write(root, LEGACY, {"system": {}})
    _write(root, "schedules.json", {"schedules": [{"id": "a"}]})
    _write(root, "pv-input-watch.json", {})
    real = runtime_state.atomic_write_bytes

    def full_disk(path, raw, **kwargs):
        if os.path.basename(path).startswith("runtime-state.json"):
            raise OSError(28, "No space left on device")
        return real(path, raw, **kwargs)

    monkeypatch.setattr(runtime_state, "atomic_write_bytes", full_disk)

    with pytest.raises(OSError):
        runtime_state.move_runtime_state_into_data(root)

    assert sorted(os.listdir(os.path.join(root, "data"))) == []
    assert sorted(os.listdir(root)) == ["data", "pv-input-watch.json", "runtime-state.json", "runtime-state.json.lock", "schedules.json", "schedules.json.lock"]
    assert paths.runtime_state_setting({}, root) == "runtime-state.json"


def test_the_ems_start_moves_the_runtime_state_before_it_opens_it():
    import ast
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "ems-solarflow-api-control.py").read_text(encoding="utf-8")
    main = next(node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef) and node.name == "main")
    body = ast.get_source_segment(source, main)

    gate = body.index("cfg.runtime_state_moves_into_data()")
    move = body.index("move_runtime_state_into_data(cfg.BASE_DIR)")
    opened = body.index("start_runtime_state(")
    assert gate < move < opened


def test_the_config_upgrade_never_names_the_runtime_state_path_so_the_start_still_moves_it():
    from ems.diagnostics import diagnose_missing_template_keys

    plan = cfg.build_config_upgrade_plan({"system": {}, "devices": [{"name": "WR1", "ip": "10.20.30.5"}]}, None)

    assert "runtime_state_path" not in plan["upgraded_config"]["system"]
    assert "runtime_state_path" not in plan["upgraded_config"]["storage"]
    assert "storage.runtime_state_path" not in [item["path"] for item in plan["add"]]
    assert "storage.runtime_state_path" not in diagnose_missing_template_keys(
        {"storage": {}}, {"storage": {"runtime_state_path": "data/runtime-state.json"}}
    )


def test_the_dashboard_restores_a_backup_from_before_the_move_called_as_its_server_calls_it(tmp_path):
    from dashboard import maintenance

    root = str(tmp_path / "proj")
    os.makedirs(root)
    config = _legacy_project(root)
    archive = backup.create_config_backup(
        config, base_dir=root, config_path=os.path.join(root, "config.json"), backup_dir=backup.default_backup_dir(root)
    )
    runtime_state.move_runtime_state_into_data(root)
    served = os.path.join(root, DATA)

    allowed = maintenance._config_restore_paths(config, root, runtime_state_path=served)
    plan = maintenance.restore_plan(root, os.path.basename(archive), None, config, runtime_state_path=served)

    assert {"runtime-state.json", "schedules.json", "data/runtime-state.json", "data/schedules.json"} <= allowed
    assert {action["path"] for action in plan["actions"]} >= {"runtime-state.json", "schedules.json"}
    named = maintenance._config_restore_paths({"system": {"runtime_state_path": "data/runtime-state.json"}}, root, runtime_state_path=served)
    assert "data/schedules.json" in named and "runtime-state.json" not in named


def test_a_start_whose_config_names_the_old_file_after_the_move_runs_and_writes_there(tmp_path):
    from ems.schedule_store import ScheduleStore

    root = str(tmp_path)
    _write(root, LEGACY, {"system": {}, "devices": {}})
    _write(root, "schedules.json", {"schedules": []})
    runtime_state.move_runtime_state_into_data(root)

    state = runtime_state.start_runtime_state(os.path.join(root, LEGACY), {"system": {}, "devices": {}}, None)
    state.save_atomic()
    with ScheduleStore(os.path.join(root, "schedules.json"))._exclusive():
        pass

    assert os.path.exists(os.path.join(root, LEGACY))
    assert not paths.moved_into_data(os.path.join(root, LEGACY))


def _live_start_flag(tmp_path, **flags):
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({
        "system": {"dry_run": False}, "grid_meter": {"type": "shelly", "ip": "10.20.30.50"},
        "devices": [{"name": "WR1", "ip": "10.20.30.5", "sn": "SN1"}],
    }))
    args = SimpleNamespace(config=str(config_path), dry_run=False, simulate=False, replay=None, self_test=False, preflight=False)
    for key, value in flags.items():
        setattr(args, key, value)
    snapshot = {name: getattr(cfg, name) for name in dir(cfg) if name.isupper()}
    try:
        cfg.load_config(args, str(tmp_path))
        return cfg.START_MAY_MOVE_RUNTIME_STATE, cfg.runtime_state_moves_into_data()
    finally:
        for name, value in snapshot.items():
            setattr(cfg, name, value)


def test_a_live_start_switches_the_move_on_and_a_dry_run_leaves_it_off(tmp_path, caplog):
    import logging

    caplog.set_level(logging.CRITICAL)
    assert _live_start_flag(tmp_path) == (True, True)
    assert _live_start_flag(tmp_path, dry_run=True) == (False, False)


def test_the_copies_take_their_names_before_any_old_file_is_renamed_and_the_runtime_state_last(tmp_path, monkeypatch):
    root = str(tmp_path)
    _write(root, LEGACY, {"system": {}})
    _write(root, LEGACY + ".last-good", {"system": {}})
    _write(root, "schedules.json", {"schedules": []})
    replaced = []
    real = os.replace

    def recording(source, destination):
        replaced.append((os.path.basename(source), os.path.basename(destination)))
        return real(source, destination)

    monkeypatch.setattr(runtime_state.os, "replace", recording)
    runtime_state.move_runtime_state_into_data(root)

    into_place = [index for index, (source, _) in enumerate(replaced) if source.endswith(runtime_state.MOVING_INTO_DATA_SUFFIX)]
    renamed = [index for index, (_, destination) in enumerate(replaced) if destination.endswith(paths.MOVED_TO_DATA_SUFFIX)]
    assert into_place and renamed and max(into_place) < min(renamed)
    assert replaced[max(into_place)][1] == "runtime-state.json"


def test_a_writer_that_creates_the_file_it_found_before_the_move_is_refused_too(tmp_path):
    """The Admin's create path: the file is gone when it holds the lock, so it would create it again beside the installation."""

    root = str(tmp_path)
    _write(root, LEGACY, {"system": {"enabled": False}})
    runtime_state.move_runtime_state_into_data(root)
    found_before = runtime_state.RuntimeState(os.path.join(root, LEGACY), {"system": {}, "devices": {}})

    with pytest.raises(ValueError, match="moved into data"):
        found_before.load_or_create()
    assert not os.path.exists(os.path.join(root, LEGACY))
    assert _read(root, DATA) == {"system": {"enabled": False}}

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A config.json at the install root moves into ``config/`` once, and is never read there again.

Native installs set up before 2026-07-05 kept their config at the root, and the
resolvers fell back to it. v0.11.0 reads only ``config/config.json``: the EMS
and emsctl move a root file there the first time they look for a config.
"""

import json
import os
import stat

import pytest

from ems import paths

pytestmark = [pytest.mark.unit, pytest.mark.config]


def test_the_resolver_never_answers_the_root_config(tmp_path, monkeypatch):
    monkeypatch.delenv("EMS_CONFIG_FILE", raising=False)
    (tmp_path / "config.json").write_text("{}")

    assert paths.resolve_config_path(base_dir=tmp_path) == tmp_path / "config" / "config.json"


def test_a_root_config_moves_into_config_and_keeps_its_mode(tmp_path):
    root = tmp_path / "config.json"
    root.write_text(json.dumps({"devices": [{"name": "WR1"}]}))
    os.chmod(root, 0o600)

    moved = paths.move_root_config_into_config_dir(tmp_path)

    assert moved == tmp_path / "config" / "config.json"
    assert json.loads(moved.read_text()) == {"devices": [{"name": "WR1"}]}
    assert stat.S_IMODE(moved.stat().st_mode) == 0o600
    assert not root.exists()
    assert (tmp_path / "config.json.moved-to-config").exists()
    assert [entry.name for entry in (tmp_path / "config").iterdir()] == ["config.json"]
    assert paths.move_root_config_into_config_dir(tmp_path) is None


def test_a_config_already_in_config_wins_and_the_root_file_stays(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.json").write_text('{"kept": true}')
    (tmp_path / "config.json").write_text('{"root": true}')

    assert paths.move_root_config_into_config_dir(tmp_path) is None
    assert json.loads((tmp_path / "config" / "config.json").read_text()) == {"kept": True}
    assert (tmp_path / "config.json").exists()


def test_emsctl_moves_the_root_config_before_it_reads_one(tmp_path, monkeypatch):
    import emsctl

    monkeypatch.delenv("EMS_CONFIG_FILE", raising=False)
    monkeypatch.setattr(emsctl, "BASE_DIR", str(tmp_path))
    (tmp_path / "config.json").write_text("{}")

    class Args:
        config = None

    assert emsctl.resolve_config_path(Args()) == str(tmp_path / "config" / "config.json")
    assert (tmp_path / "config" / "config.json").exists()
    assert (tmp_path / "config.json.moved-to-config").exists()


def test_an_explicit_config_moves_nothing(tmp_path, monkeypatch):
    import emsctl

    monkeypatch.delenv("EMS_CONFIG_FILE", raising=False)
    monkeypatch.setattr(emsctl, "BASE_DIR", str(tmp_path))
    (tmp_path / "config.json").write_text("{}")

    class Args:
        config = str(tmp_path / "elsewhere.json")

    assert emsctl.resolve_config_path(Args()) == str(tmp_path / "elsewhere.json")
    assert (tmp_path / "config.json").exists()


def test_the_ems_moves_the_root_config_at_its_start_and_reads_it_from_config(tmp_path, monkeypatch):
    import shutil
    from pathlib import Path

    import ems.config as cfg

    monkeypatch.delenv("EMS_CONFIG_FILE", raising=False)
    for name in ("LOADED_DEVICES", "SETTINGS_READ_AT", "START_MAY_MOVE_OPERATING_VALUES", "START_MAY_MOVE_RUNTIME_STATE", "STARTED_RAW_CONFIG", "ARGS"):
        monkeypatch.setattr(cfg, name, getattr(cfg, name))
    monkeypatch.setattr(cfg, "_start_may_refresh_defaults", lambda args, raw: False)
    (tmp_path / "config").mkdir()
    shutil.copy(Path(__file__).resolve().parents[1] / "config" / "config.template.json", tmp_path / "config" / "config.template.json")
    (tmp_path / "config.json").write_text(json.dumps({"config_schema_version": 3, "grid_meter": {"type": "shelly", "ip": "192.0.2.9"}, "devices": []}))

    class Args:
        config = None
        simulate = replay = self_test = dry_run = preflight = False

    args = Args()
    loaded = cfg.load_config(args, base_dir=str(tmp_path))

    assert args.config == str(tmp_path / "config" / "config.json")
    assert loaded["grid_meter"]["ip"] == "192.0.2.9"
    assert (tmp_path / "config.json.moved-to-config").exists()


def test_a_backup_of_a_root_config_restores_into_config_once_it_moved(tmp_path):
    from ems import backup

    root = tmp_path / "proj"
    root.mkdir()
    config = {"system": {}, "influxdb": {"enabled": False}, "devices": [], "grid_meter": {"type": "shelly", "ip": "192.0.2.5"}}
    (root / "config.json").write_text(json.dumps(config))
    archive = backup.create_config_backup(
        config, base_dir=str(root), config_path=str(root / "config.json"), backup_dir=str(tmp_path / "backups")
    )
    paths.move_root_config_into_config_dir(root)
    (root / "config" / "config.json").write_text(json.dumps({**config, "grid_meter": {"type": "shelly", "ip": "192.0.2.99"}}))

    backup.restore_backup(archive, base_dir=str(root), on_conflict="replace")

    assert json.loads((root / "config" / "config.json").read_text())["grid_meter"]["ip"] == "192.0.2.5"
    assert not (root / "config.json").exists()


def test_the_dashboard_offers_the_root_config_name_of_an_older_backup():
    from dashboard import maintenance

    allowed = maintenance._config_restore_paths({"system": {}}, "/install", config_path="/install/config/config.json")

    assert {"config.json", "config/config.json"} <= allowed


def test_a_root_config_that_is_a_link_stays_a_link_to_the_same_file(tmp_path):
    target = tmp_path / "elsewhere.json"
    target.write_text("{}")
    (tmp_path / "config.json").symlink_to(target)

    moved = paths.move_root_config_into_config_dir(tmp_path)

    assert moved.is_symlink() and moved.resolve() == target.resolve()


def test_a_move_that_fails_is_reported_and_reads_on(tmp_path, monkeypatch, capsys):
    import emsctl

    monkeypatch.delenv("EMS_CONFIG_FILE", raising=False)
    monkeypatch.setattr(emsctl, "BASE_DIR", str(tmp_path))
    (tmp_path / "config.json").write_text("{}")

    def refuse(*_args, **_kwargs):
        raise PermissionError("read-only")

    monkeypatch.setattr(paths.shutil, "copy2", refuse)

    class Args:
        config = None
        command = "status"

    assert emsctl.resolve_config_path(Args()) == str(tmp_path / "config" / "config.json")
    assert "could not be moved" in capsys.readouterr().err
    assert (tmp_path / "config.json").exists() and not any((tmp_path / "config").glob("*.moving"))


def test_read_only_runs_move_nothing(tmp_path, monkeypatch):
    import emsctl
    import ems.config as cfg

    monkeypatch.delenv("EMS_CONFIG_FILE", raising=False)
    monkeypatch.setattr(emsctl, "BASE_DIR", str(tmp_path))
    (tmp_path / "config.json").write_text("{}")

    class Diagnose:
        config = None
        command = "diagnose"

    emsctl.resolve_config_path(Diagnose())
    for name in ("LOADED_DEVICES", "SETTINGS_READ_AT", "START_MAY_MOVE_OPERATING_VALUES", "START_MAY_MOVE_RUNTIME_STATE", "STARTED_RAW_CONFIG", "ARGS"):
        monkeypatch.setattr(cfg, name, getattr(cfg, name))

    class Simulation:
        config = None
        simulate = True
        replay = self_test = dry_run = preflight = False

    cfg.load_config(Simulation(), base_dir=str(tmp_path))

    assert (tmp_path / "config.json").exists() and not (tmp_path / "config").exists()


def test_a_root_config_the_install_still_runs_from_is_restored_where_it_is(tmp_path):
    """An install that names its root config explicitly keeps it there; its own backup restores into it."""

    from ems import backup

    root = tmp_path / "proj"
    root.mkdir()
    config = {"system": {}, "influxdb": {"enabled": False}, "devices": [], "grid_meter": {"type": "shelly", "ip": "192.0.2.5"}}
    (root / "config.json").write_text(json.dumps(config))
    archive = backup.create_config_backup(
        config, base_dir=str(root), config_path=str(root / "config.json"), backup_dir=str(tmp_path / "backups")
    )
    (root / "config.json").write_text(json.dumps({**config, "grid_meter": {"type": "shelly", "ip": "192.0.2.99"}}))

    backup.restore_backup(archive, base_dir=str(root), on_conflict="replace")

    assert json.loads((root / "config.json").read_text())["grid_meter"]["ip"] == "192.0.2.5"
    assert not (root / "config").exists()

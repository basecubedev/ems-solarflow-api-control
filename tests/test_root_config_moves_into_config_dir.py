# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A config.json at the install root moves into ``config/`` once, and is never read there again.

Native installs set up before 2026-07-05 kept their config at the root, and the
resolvers fell back to it. v0.11.0 reads only ``config/config.json``: the EMS
moves a root file there at its first start that names no config file; emsctl
and diagnose read the waiting file where it is, name it, and move nothing,
since only the EMS knows how it is started.
"""

import json
import os
import stat
from pathlib import Path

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


def test_emsctl_reads_a_waiting_root_config_where_it_is_and_moves_nothing(tmp_path, monkeypatch, capsys):
    import emsctl

    monkeypatch.delenv("EMS_CONFIG_FILE", raising=False)
    monkeypatch.setattr(emsctl, "BASE_DIR", str(tmp_path))
    (tmp_path / "config.json").write_text("{}")

    class Args:
        config = None
        command = "status"

    args = Args()

    assert emsctl.resolve_config_path(args) == str(tmp_path / "config.json")
    assert args.config_waiting is True
    assert (tmp_path / "config.json").exists() and not (tmp_path / "config").exists()
    err = capsys.readouterr().err
    assert str(tmp_path / "config.json") in err and "emsctl reads it there until the next EMS start" in err


def _install_with_a_waiting_root_config(tmp_path, monkeypatch, config):
    import emsctl

    monkeypatch.delenv("EMS_CONFIG_FILE", raising=False)
    monkeypatch.setattr(emsctl, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(paths, "BASE_DIR", str(tmp_path))
    (tmp_path / "config.json").write_text(json.dumps(config))
    return emsctl


def test_emsctl_switches_off_the_runtime_state_the_waiting_root_config_names(tmp_path, monkeypatch, capsys):
    emsctl = _install_with_a_waiting_root_config(tmp_path, monkeypatch, {"system": {"runtime_state_path": "state/rs.json"}})

    assert emsctl.main(["system", "disable"]) == 0

    assert json.loads((tmp_path / "state" / "rs.json").read_text())["system"]["enabled"] is False
    assert not (tmp_path / "data" / "runtime-state.json").exists()
    assert not (tmp_path / "config").exists()


def test_emsctl_holds_a_waiting_root_config_s_power_limit(tmp_path, monkeypatch, capsys):
    emsctl = _install_with_a_waiting_root_config(tmp_path, monkeypatch, {"system": {"max_total_power": 900}})

    assert emsctl.main(["system", "max-power", "2000"]) == 1
    assert "900" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["completion", "bash"], ["examples"], ["help"]])
def test_emsctl_s_help_and_completion_say_nothing_of_a_waiting_root_config(tmp_path, monkeypatch, capsys, argv):
    emsctl = _install_with_a_waiting_root_config(tmp_path, monkeypatch, {})

    assert emsctl.main(argv) == 0
    assert "install root" not in capsys.readouterr().err


def _moved_by_an_ems_start_right_after(emsctl, monkeypatch, tmp_path, step="load_config"):
    template = Path(__file__).resolve().parents[1] / "config" / "config.template.json"
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.template.json").write_bytes(template.read_bytes())
    original = getattr(emsctl, step)

    def then_move(*args, **kwargs):
        result = original(*args, **kwargs)
        paths.move_root_config_into_config_dir(tmp_path)
        return result

    monkeypatch.setattr(emsctl, step, then_move)


@pytest.mark.parametrize(
    "argv, step",
    [
        (["config", "upgrade", "--yes", "--no-backup"], "load_config"),
        (["config", "init", "--yes", "--no-backup"], "resolve_config_init_backup_policy"),
    ],
)
def test_emsctl_writes_nothing_once_an_ems_start_moved_the_root_config_it_read(tmp_path, monkeypatch, capsys, argv, step):
    config = {
        "system": {"max_total_power": 900},
        "grid_meter": {"type": "shelly_pro_3em", "ip": "192.0.2.10"},
        "devices": [{"name": "WR1", "ip": "192.0.2.20", "sn": "SN1"}],
    }
    emsctl = _install_with_a_waiting_root_config(tmp_path, monkeypatch, config)
    _moved_by_an_ems_start_right_after(emsctl, monkeypatch, tmp_path, step)

    assert emsctl.main(argv) == 2

    assert "nothing was written" in capsys.readouterr().err
    assert not (tmp_path / "config.json").exists()
    assert json.loads((tmp_path / "config" / "config.json").read_text()) == config


def test_emsctl_refreshes_no_comments_once_an_ems_start_moved_the_root_config_it_read(tmp_path, monkeypatch, capsys):
    import argparse

    emsctl = _install_with_a_waiting_root_config(tmp_path, monkeypatch, {})
    monkeypatch.setattr(emsctl.config_mod, "template_comment_differences", lambda _config, _base: ["_comment"])
    monkeypatch.setattr(emsctl.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(emsctl, "prompt_comment_refresh", lambda _count: True)
    monkeypatch.setattr(emsctl, "resolve_comment_refresh_backup_policy", lambda: (False, "ok"))
    args = argparse.Namespace(config=str(tmp_path / "config.json"), config_waiting=True, yes=False, dry_run=False)
    _moved_by_an_ems_start_right_after(emsctl, monkeypatch, tmp_path)
    emsctl.load_config(args.config)

    assert emsctl.maybe_refresh_config_comments(args, {}) == 2
    assert not (tmp_path / "config.json").exists()


def test_the_restore_menu_s_diagnose_reads_a_waiting_root_config(tmp_path, monkeypatch, capsys):
    import argparse

    emsctl = _install_with_a_waiting_root_config(tmp_path, monkeypatch, {})
    seen = []
    monkeypatch.setattr(emsctl.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(emsctl, "prompt_text", lambda _label, default=None: "y")
    monkeypatch.setattr(emsctl, "handle_diagnose_command", seen.append)
    args = argparse.Namespace(config=str(tmp_path / "config.json"), config_explicit=False, runtime_state=None, dashboard_auth=None)

    emsctl.print_restore_done(args, {})

    assert (seen[0].config, seen[0].config_waiting) == (str(tmp_path / "config.json"), True)
    assert "install root" not in capsys.readouterr().err


def _diagnose_checks(emsctl, argv, capsys):
    emsctl.main(argv)
    report = json.loads(capsys.readouterr().out)
    return {check["code"]: check for check in report["checks"]}


def test_diagnose_reads_a_waiting_root_config_and_names_it(tmp_path, monkeypatch, capsys):
    emsctl = _install_with_a_waiting_root_config(tmp_path, monkeypatch, {})

    checks = _diagnose_checks(emsctl, ["diagnose", "--json"], capsys)

    assert "config_missing" not in checks
    assert checks["config_valid_json"]["level"] == "ok"
    assert checks["config_at_install_root"]["level"] == "warning"
    assert str(tmp_path / "config.json") in checks["config_at_install_root"]["message"]
    assert not (tmp_path / "config").exists()


def test_diagnose_of_config_dir_names_the_root_config_waiting_to_move_there(tmp_path, monkeypatch, capsys):
    emsctl = _install_with_a_waiting_root_config(tmp_path, monkeypatch, {})
    config_path = tmp_path / "config" / "config.json"

    checks = _diagnose_checks(emsctl, ["--config", str(config_path), "diagnose", "--json"], capsys)

    assert checks["config_missing"]["message"].startswith(f"config.json missing: {config_path}")
    assert str(tmp_path / "config.json") in checks["config_missing"]["message"]
    assert "config_at_install_root" not in checks


def test_diagnose_names_a_waiting_root_config(tmp_path):
    from ems import diagnostics

    config_path = str(tmp_path / "config" / "config.json")
    assert diagnostics.diagnose_config_missing_message(config_path) == f"config.json missing: {config_path}"

    (tmp_path / "config.json").write_text("{}")
    message = diagnostics.diagnose_config_missing_message(config_path)

    assert message.startswith(f"config.json missing: {config_path}")
    assert str(tmp_path / "config.json") in message and "the next EMS start moves it" in message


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


def test_a_restore_writes_no_root_config_once_an_ems_start_moved_it_during_the_restore(tmp_path):
    from ems import backup

    root = tmp_path / "proj"
    root.mkdir()
    config = {"system": {"max_total_power": 600}, "influxdb": {"enabled": False}, "devices": []}
    (root / "config.json").write_text(json.dumps(config))
    archive = backup.create_config_backup(
        config, base_dir=str(root), config_path=str(root / "config.json"), backup_dir=str(tmp_path / "backups")
    )
    (root / "config.json").write_text(json.dumps({**config, "system": {"max_total_power": 900}}))

    def ems_starts_while_asked(_entry):
        paths.move_root_config_into_config_dir(root)
        return "replace"

    with pytest.raises(backup.BackupError, match="run the restore again"):
        backup.restore_backup(archive, base_dir=str(root), conflict_resolver=ems_starts_while_asked)

    assert not (root / "config.json").exists()
    assert json.loads((root / "config" / "config.json").read_text())["system"]["max_total_power"] == 900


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


def test_a_move_the_ems_start_cannot_make_is_reported_and_leaves_no_half(tmp_path, monkeypatch):
    import ems.config as cfg

    monkeypatch.delenv("EMS_CONFIG_FILE", raising=False)
    for name in ("LOADED_DEVICES", "SETTINGS_READ_AT", "START_MAY_MOVE_OPERATING_VALUES", "START_MAY_MOVE_RUNTIME_STATE", "STARTED_RAW_CONFIG", "ARGS"):
        monkeypatch.setattr(cfg, name, getattr(cfg, name))
    (tmp_path / "config.json").write_text("{}")
    said = []
    monkeypatch.setattr(cfg, "_emit_startup_config_message", lambda level, text: said.append(text))

    def refuse(*_args, **_kwargs):
        raise PermissionError("read-only")

    monkeypatch.setattr(paths.shutil, "copy2", refuse)

    class Args:
        config = None
        simulate = replay = self_test = dry_run = preflight = False

    with pytest.raises(SystemExit):
        cfg.load_config(Args(), base_dir=str(tmp_path))

    assert any("could not be moved" in text for text in said)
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


def test_config_init_writes_no_second_config_beside_a_waiting_root_one(tmp_path, monkeypatch, capsys):
    import emsctl

    monkeypatch.delenv("EMS_CONFIG_FILE", raising=False)
    monkeypatch.setattr(emsctl, "BASE_DIR", str(tmp_path))
    (tmp_path / "config.json").write_text("{}")

    class Args:
        config = str(tmp_path / "config" / "config.json")
        yes = True
        dry_run = False
        backup = None

    assert emsctl.handle_config_init_command(Args(), {}) == 2
    assert "still at the install root" in capsys.readouterr().err
    assert not (tmp_path / "config").exists()

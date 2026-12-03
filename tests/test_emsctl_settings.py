# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""emsctl settings, get and set: every setting by its name, whichever file holds it.

An operating value is read from and written to the runtime state through the
one runtime command path; an installation value is read from config.json and
never written; a name that is neither is refused with the names close to it.
"""

import hashlib
import json
from types import SimpleNamespace

import emsctl
import pytest

from ems import runtime_commands, settings_cli
from ems.runtime_state import PLACEHOLDER_SEEDED_KEY, config_digest, request_runtime_reset

pytestmark = [pytest.mark.integration, pytest.mark.config]


def _config(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "system": {
            "enabled": True,
            "max_total_power": 900,
            "max_device_power": 800,
            "loop_interval": 5,
            "min_output_limit": 35,
        },
        "winter": {"enabled": False, "policies": {"pv_battery": "solar_morning_step"}},
        "devices": [{"name": "WR1", "ip": "192.0.2.20", "sn": "SN-TEST-0001", "max_power": 700}],
        "grid_meter": {"type": "shelly", "ip": "192.0.2.10", "token": "meter-secret"},
    }))
    return path


def _run(tmp_path, capsys, *args):
    config = tmp_path / "config.json"
    if not config.exists():
        _config(tmp_path)
    code = emsctl.main([
        "--config", str(config),
        "--runtime-state", str(tmp_path / "runtime-state.json"),
        "--dashboard-auth", str(tmp_path / "dashboard-auth.json"),
        *args,
    ])
    out, err = capsys.readouterr()
    return code, out, err


def _runtime(tmp_path):
    return json.loads((tmp_path / "runtime-state.json").read_text())


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_settings_lists_every_value_the_writer_accepts_once(tmp_path, capsys):
    code, out, _err = _run(tmp_path, capsys, "settings", "--json")

    names = [row["name"] for row in json.loads(out)["settings"]]
    expected = (
        [f"system.{key}" for key in runtime_commands.SYSTEM_FIELDS]
        + [f"{section}.{key}" for section, fields in runtime_commands.SECTION_FIELDS.items() for key in fields]
        + [f"devices.WR1.{key}" for key in runtime_commands.WRITABLE_DEVICE_FIELDS]
    )
    assert code == 0
    assert names == expected
    assert len(set(names)) == len(names)


def test_settings_shows_value_range_and_default(tmp_path, capsys):
    code, out, _err = _run(tmp_path, capsys, "settings", "system.output_control")

    line = next(line for line in out.splitlines() if line.startswith("system.output_control.ramp_up_w_per_cycle "))
    assert code == 0
    assert line.split() == ["system.output_control.ramp_up_w_per_cycle", "500", "0..5000", "500"]
    assert "system.deadband" not in out
    assert str(tmp_path / "config.json") in out


def test_settings_names_what_set_accepts_for_every_value(tmp_path, capsys):
    code, out, _err = _run(tmp_path, capsys, "settings", "--json")

    rows = json.loads(out)["settings"]
    assert code == 0
    assert [row["name"] for row in rows if not row["allowed"]] == []


def test_set_clears_a_place_with_the_word_settings_shows_for_no_value(tmp_path, capsys):
    code, out, _err = _run(tmp_path, capsys, "set", "forecast.latitude", "48.1")
    assert code == 0, out
    assert _runtime(tmp_path)["forecast"]["latitude"] == 48.1

    code, out, _err = _run(tmp_path, capsys, "set", "forecast.latitude", settings_cli.UNSET)
    assert code == 0, out
    assert _runtime(tmp_path)["forecast"]["latitude"] is None

    code, out, _err = _run(tmp_path, capsys, "get", "forecast.latitude")
    assert code == 0
    assert out.splitlines()[0] == f"forecast.latitude = {settings_cli.UNSET}"


def test_settings_refuses_a_prefix_that_names_nothing(tmp_path, capsys):
    code, _out, err = _run(tmp_path, capsys, "settings", "wintr")

    assert code == 1
    assert "no operating value is named wintr" in err


@pytest.mark.parametrize(
    ("name", "text", "path", "stored"),
    [
        ("system.enabled", "off", ("system", "enabled"), False),
        ("system.enabled", " Enabled\u00a0", ("system", "enabled"), True),
        ("system.enabled", "disabled", ("system", "enabled"), False),
        ("system.deadband", "30", ("system", "deadband"), 30),
        ("system.output_control.ramp_up_w_per_cycle", "400", ("system", "output_control", "ramp_up_w_per_cycle"), 400),
        ("system.output_control.ema_alpha", "0.5", ("system", "output_control", "ema_alpha"), 0.5),
        ("winter.months", "11,12,1,2", ("winter", "months"), [11, 12, 1, 2]),
        ("ac_charge_control.charge_start_w", "200", ("ac_charge_control", "charge_start_w"), 200),
        ("battery_full_charge_assist.force_time", "9:05", ("battery_full_charge_assist", "force_time"), "09:05"),
        ("devices.WR1.ac_charge_enabled", "off", ("devices", "WR1", "ac_charge_enabled"), False),
        ("devices.WR1.ac_charge_power_w", "max", ("devices", "WR1", "ac_charge_power_w"), None),
        ("devices.WR1.light", "off", ("devices", "WR1", "light"), "off"),
        ("devices.WR1.max_power", "600", ("devices", "WR1", "max_power"), 600),
    ],
)
def test_set_writes_an_operating_value_that_get_reads_back(tmp_path, capsys, name, text, path, stored):
    code, out, _err = _run(tmp_path, capsys, "set", name, text)

    value = _runtime(tmp_path)
    for part in path:
        value = value[part]
    assert code == 0, out
    assert value == stored
    assert "takes it at its next cycle" in out
    assert "does not last" not in _err
    assert "switches this device off" not in _err

    code, out, _err = _run(tmp_path, capsys, "get", name, "--json")
    row = json.loads(out)
    assert code == 0
    assert row["kind"] == "operation"
    assert row["value"] == stored
    assert row["file"] == str(tmp_path / "runtime-state.json")


@pytest.mark.parametrize(
    ("name", "text", "message"),
    [
        ("system.deadband", "999", "deadband must be between 0 and 500"),
        ("system.max_total_power", "1000", "max_total_power must be between 0 and 900"),
        ("devices.WR1.max_power", "750", "max_power must be between 0 and 700"),
        ("system.enabled", "maybe", "the value must be on or off"),
        ("winter.months", "13", "months must list months from 1 to 12"),
    ],
)
def test_set_refuses_what_the_writer_refuses_and_changes_nothing(tmp_path, capsys, name, text, message):
    _run(tmp_path, capsys, "status")
    before = _digest(tmp_path / "runtime-state.json")

    code, _out, err = _run(tmp_path, capsys, "set", name, text)

    assert code == 1
    assert message in err
    assert _digest(tmp_path / "runtime-state.json") == before


def test_set_refuses_an_installation_value_and_names_the_file_that_holds_it(tmp_path, capsys):
    config = _config(tmp_path)
    before = _digest(config)

    code, _out, err = _run(tmp_path, capsys, "set", "grid_meter.ip", "192.0.2.99")

    assert code == 1
    assert f"grid_meter.ip is an installation value: it lives in {config}" in err
    assert "next EMS start" in err
    assert _digest(config) == before
    assert not (tmp_path / "runtime-state.json").exists()


def test_get_reads_an_installation_value_from_the_config(tmp_path, capsys):
    code, out, _err = _run(tmp_path, capsys, "get", "devices.WR1.ip")

    assert code == 0
    assert out.splitlines()[0] == "devices.WR1.ip = 192.0.2.20"
    assert f"installation value in {tmp_path / 'config.json'}" in out


def test_get_never_prints_a_secret(tmp_path, capsys):
    code, out, _err = _run(tmp_path, capsys, "get", "grid_meter.token", "--json")
    group_code, _group_out, group_err = _run(tmp_path, capsys, "get", "grid_meter")

    assert code == 0
    assert json.loads(out)["value"] == "<redacted>"
    assert group_code == 1
    assert "type, ip, token" in group_err
    assert "meter-secret" not in out + group_err


def test_get_names_the_installation_limit_above_an_operating_power(tmp_path, capsys):
    code, out, _err = _run(tmp_path, capsys, "get", "system.max_total_power")

    assert code == 0
    assert "operating value in" in out
    assert f"limit 900 from {tmp_path / 'config.json'}" in out


def test_get_refuses_a_group_of_operating_values(tmp_path, capsys):
    code, _out, err = _run(tmp_path, capsys, "get", "winter")

    assert code == 1
    assert "winter is a group of operating values: emsctl settings winter lists them" in err


def test_an_unknown_name_is_refused_with_the_full_name_it_resembles(tmp_path, capsys):
    code, _out, err = _run(tmp_path, capsys, "set", "ramp_up_w_per_cycle", "400")

    assert code == 1
    assert "unknown setting ramp_up_w_per_cycle; did you mean system.output_control.ramp_up_w_per_cycle" in err


def test_set_warns_that_a_placeholder_seeded_state_drops_the_value(tmp_path, capsys):
    _run(tmp_path, capsys, "status")
    state = _runtime(tmp_path)
    state[PLACEHOLDER_SEEDED_KEY] = True
    (tmp_path / "runtime-state.json").write_text(json.dumps(state))

    code, _out, err = _run(tmp_path, capsys, "set", "system.deadband", "30")

    assert code == 0
    assert "this value does not last" in err


def test_set_warns_that_a_pending_setup_reset_drops_the_value(tmp_path, capsys):
    config = _config(tmp_path)
    request_runtime_reset(str(tmp_path / "runtime-state.json"), config_digest(config.read_bytes()))

    code, _out, err = _run(tmp_path, capsys, "set", "winter.months", "1,2")

    assert code == 0
    assert "A fresh setup's reset is pending" in err


def test_a_group_name_is_no_value_to_set(tmp_path, capsys):
    code, _out, err = _run(tmp_path, capsys, "set", "system.output_control", "3")

    assert code == 1
    assert "system.output_control is a group of operating values: set takes one of them" in err
    assert not (tmp_path / "runtime-state.json").exists()


def _dotted_devices(tmp_path):
    config = json.loads(_config(tmp_path).read_text())
    config["devices"] = [
        {"name": "WR", "ip": "192.0.2.20", "sn": "SN-A", "max_power": 700},
        {"name": "WR.2", "ip": "192.0.2.21", "sn": "SN-B", "max_power": 600, "enabled": False},
    ]
    (tmp_path / "config.json").write_text(json.dumps(config))


def test_a_device_name_with_a_dot_is_its_whole_name(tmp_path, capsys):
    _dotted_devices(tmp_path)

    code, out, _err = _run(tmp_path, capsys, "get", "devices.WR.2.ip")
    listed_code, listed, _listed_err = _run(tmp_path, capsys, "settings", "devices.WR", "--json")

    names = [row["name"] for row in json.loads(listed)["settings"]]
    assert (code, listed_code) == (0, 0)
    assert out.splitlines()[0] == "devices.WR.2.ip = 192.0.2.21"
    assert names == [f"devices.WR.{key}" for key in runtime_commands.WRITABLE_DEVICE_FIELDS]


def test_settings_for_a_device_lists_that_device_alone(tmp_path, capsys):
    _dotted_devices(tmp_path)
    config = json.loads((tmp_path / "config.json").read_text())
    config["devices"][1]["enabled"] = True
    (tmp_path / "config.json").write_text(json.dumps(config))

    code, out, _err = _run(tmp_path, capsys, "settings", "devices.WR", "--json")
    other_code, other, _other_err = _run(tmp_path, capsys, "settings", "devices.WR.2", "--json")

    assert (code, other_code) == (0, 0)
    assert {row["device"] for row in json.loads(out)["settings"]} == {"WR"}
    assert {row["device"] for row in json.loads(other)["settings"]} == {"WR.2"}


def test_a_device_the_config_switches_off_is_named_as_such(tmp_path, capsys):
    _dotted_devices(tmp_path)
    _run(tmp_path, capsys, "status")
    state = _runtime(tmp_path)
    state["devices"]["WR.2"] = {**state["devices"]["WR"], "identity": "SN-B"}
    (tmp_path / "runtime-state.json").write_text(json.dumps(state))

    get_code, got, _get_err = _run(tmp_path, capsys, "get", "devices.WR.2.enabled")
    set_code, _set_out, set_err = _run(tmp_path, capsys, "set", "devices.WR.2.enabled", "on")
    _code, active, _err = _run(tmp_path, capsys, "get", "devices.WR.enabled")

    _list_code, listed, _list_err = _run(tmp_path, capsys, "settings", "devices")

    assert (get_code, set_code) == (0, 0)
    assert "switches this device off (devices[].enabled)" in got
    assert "switches this device off (devices[].enabled)" in set_err
    assert "switches this device off" not in active
    note = [line for line in listed.splitlines() if "switches this device off" in line]
    assert len(note) == 1
    assert note[0].startswith(f"WR.2: {tmp_path / 'config.json'} switches this device off")


def test_a_runtime_entry_under_another_name_is_joined_to_its_config_entry_by_serial():
    config = {"devices": [{"name": "WR-new", "sn": "SN-B", "enabled": False}]}
    runtime = {"devices": {"WR-old": {"enabled": True, "identity": "SN-B"}}}

    assert settings_cli.config_activation("WR-old", config, runtime) is False
    assert settings_cli.config_activation("WR-other", config, {"devices": {"WR-other": {}}}) is True


def test_get_and_settings_write_nothing(tmp_path, capsys):
    _run(tmp_path, capsys, "settings")
    _run(tmp_path, capsys, "get", "system.deadband")

    assert not (tmp_path / "runtime-state.json").exists()


def test_get_names_a_storage_path_the_config_still_holds_under_its_older_key(tmp_path, capsys):
    path = _config(tmp_path)
    config = json.loads(path.read_text())
    config["battery_full_charge_assist"] = {"state_database_path": "data/st-old.sqlite"}
    path.write_text(json.dumps(config))

    code, out, _err = _run(tmp_path, capsys, "get", "storage.state_database_path")

    assert code == 0
    assert out.splitlines()[0] == "storage.state_database_path = data/st-old.sqlite"
    assert "held under battery_full_charge_assist.state_database_path" in out

    config["storage"] = {"state_database_path": "data/st-new.sqlite"}
    path.write_text(json.dumps(config))
    code, out, _err = _run(tmp_path, capsys, "get", "storage.state_database_path")

    assert out.splitlines()[0] == "storage.state_database_path = data/st-new.sqlite"
    assert "held under" not in out


def test_set_reaches_a_device_switched_off_in_the_config_before_the_first_ems_start(tmp_path, capsys):
    path = _config(tmp_path)
    config = json.loads(path.read_text())
    config["devices"].append({"name": "WR3", "ip": "192.0.2.23", "sn": "SN-TEST-0003", "enabled": False})
    path.write_text(json.dumps(config))

    code, out, err = _run(tmp_path, capsys, "set", "devices.WR3.max_power", "300")

    assert code == 0, out + err
    assert _runtime(tmp_path)["devices"]["WR3"]["max_power"] == 300
    assert "switches this device off" in out + err
    assert "devices.WR3.max_power" in emsctl.completion_setting_words(config)["set"]


def test_set_takes_every_switch_word_the_one_check_reads():
    from ems import settings_cli, value_rules

    setting = SimpleNamespace(kind="bool", name="system.enabled")

    assert {word: settings_cli.parsed(setting, word) for word in value_rules.TRUE_WORDS} == dict.fromkeys(value_rules.TRUE_WORDS, True)
    assert {word: settings_cli.parsed(setting, word) for word in value_rules.FALSE_WORDS} == dict.fromkeys(value_rules.FALSE_WORDS, False)


def test_set_writes_back_every_seeded_operating_value_as_get_shows_it():
    """``get``'s words for each value a new installation holds go back through ``set`` and its writer unchanged."""

    from ems import config_catalog, runtime_devices, runtime_state, settings_cli
    from ems import runtime_commands as rc
    from ems.config import section_at

    template = json.loads(config_catalog.render_default_template())
    runtime = runtime_state.build_runtime_defaults([])
    runtime["devices"] = {
        entry["name"]: runtime_devices.device_seed(entry, template["system"]["max_device_power"]) for entry in template["devices"]
    }
    changed = []
    written = 0
    for setting in settings_cli.operating_settings(runtime):
        value = settings_cli.current_value(setting, runtime)
        holder = runtime["devices"][setting.device] if setting.scope == "devices" else section_at(runtime, setting.scope) or {}
        if setting.key not in holder:
            continue
        back = settings_cli.parsed(setting, settings_cli.shown(setting.kind, value))
        if setting.scope == "system":
            stored = rc.validate_system_values({setting.key: back})
        elif setting.scope == "devices":
            stored = rc.validate_device_values(setting.device, {setting.key: back})
        else:
            stored = rc.validate_section_values(setting.scope, {setting.key: back})
        if stored != {setting.key: value}:
            changed.append((setting.name, value, stored))
        written += 1

    assert changed == []
    assert written >= 90


def test_set_writes_the_time_zone_into_the_config_by_the_admins_rules(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("ems.paths.BASE_DIR", str(tmp_path))
    code, out, err = _run(tmp_path, capsys, "set", "system.timezone", " Europe/Berlin ")

    assert code == 0, err
    assert json.loads((tmp_path / "config.json").read_text())["system"]["timezone"] == "Europe/Berlin"
    assert "system.timezone: - -> Europe/Berlin" in out
    assert "next EMS start" in out

    code, out, err = _run(tmp_path, capsys, "set", "system.timezone", "-")

    assert code == 0, err
    assert "timezone" not in json.loads((tmp_path / "config.json").read_text())["system"]
    assert list((tmp_path / "data" / "backups").iterdir())


def test_set_refuses_a_time_zone_the_zone_database_does_not_know_and_writes_nothing(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("ems.paths.BASE_DIR", str(tmp_path))
    path = _config(tmp_path)
    before = _digest(path)

    code, _out, err = _run(tmp_path, capsys, "set", "system.timezone", "Mars/Olympus")

    assert code != 0
    assert "time zone" in err
    assert _digest(path) == before


def test_set_refuses_when_no_backup_can_be_made_or_the_config_changes_meanwhile(tmp_path, monkeypatch):
    from ems import config as config_mod
    from ems import settings_cli

    monkeypatch.setattr("ems.paths.BASE_DIR", str(tmp_path))
    path = _config(tmp_path)
    config = json.loads(path.read_text())

    def no_backup(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(config_mod, "_create_startup_config_backup", no_backup)
    before = _digest(path)
    with pytest.raises(settings_cli.SettingError, match="no backup"):
        settings_cli.set_installation_value(config, "system.timezone", "Europe/Berlin", config_path=str(path))
    assert _digest(path) == before

    def racing_backup(*args, **kwargs):
        path.write_text(path.read_text().replace("900", "901"))

    monkeypatch.setattr(config_mod, "_create_startup_config_backup", racing_backup)
    with pytest.raises(settings_cli.SettingError, match="changed while emsctl wrote it"):
        settings_cli.set_installation_value(config, "system.timezone", "Europe/Berlin", config_path=str(path))
    assert "timezone" not in json.loads(path.read_text())["system"]


def test_set_writes_no_installation_value_into_a_root_config_an_ems_start_moved(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("ems.paths.BASE_DIR", str(tmp_path))
    monkeypatch.setattr(emsctl, "root_config_moved_since_read", lambda args: "config/config.json appeared while emsctl ran")
    path = _config(tmp_path)
    before = _digest(path)

    code, _out, err = _run(tmp_path, capsys, "set", "system.timezone", "Europe/Berlin")

    assert code == 2
    assert "appeared while emsctl ran" in err
    assert _digest(path) == before


def test_set_writes_the_live_files_directory_and_still_refuses_other_installation_values(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("ems.paths.BASE_DIR", str(tmp_path))
    code, out, err = _run(tmp_path, capsys, "set", "storage.live_dir", "/run/ems-solarflow")

    assert code == 0, err
    assert json.loads((tmp_path / "config.json").read_text())["storage"]["live_dir"] == "/run/ems-solarflow"
    assert "outside data/" in err

    code, out, err = _run(tmp_path, capsys, "set", "storage.live_dir", "data/live-ram")

    assert code == 0, err
    assert "outside data/" not in err

    code, _out, err = _run(tmp_path, capsys, "set", "grid_meter.ip", "192.0.2.99")

    assert code != 0
    assert "installation value" in err


def test_set_keeps_the_configs_own_layout_and_refuses_a_config_changed_since_it_was_read(tmp_path, monkeypatch):
    from ems import settings_cli

    monkeypatch.setattr("ems.paths.BASE_DIR", str(tmp_path))
    path = _config(tmp_path)
    config = json.loads(path.read_text())
    path.write_text(json.dumps(config, indent=2).replace('\n  "winter"', '\n\n  "winter"', 1) + "\n")

    settings_cli.set_installation_value(config, "system.timezone", "Europe/Berlin", config_path=str(path))

    written = path.read_text()
    assert json.loads(written)["system"]["timezone"] == "Europe/Berlin"
    assert "\n\n  \"winter\"" in written

    with pytest.raises(settings_cli.SettingError, match="changed since emsctl read it"):
        settings_cli.set_installation_value(config, "system.timezone", "Asia/Bangkok", config_path=str(path))
    assert json.loads(path.read_text())["system"]["timezone"] == "Europe/Berlin"

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
import argparse
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys

import emsctl
import pytest

from ems import config as cfg
from ems import config_init as config_init_mod
from ems.zendure import device_settings
from ems import runtime_commands
from ems import settings_cli
from ems.retired_defaults import DEFAULTS_REVISION

from _emsctl_test_helpers import (
    EMSCTL,
    ROOT,
    assert_diagnose_help_discovery,
    assert_diagnose_option_flags,
    config_args,
    patch_emsctl_base,
    run_emsctl,
    run_emsctl_no_args,
    runtime_state,
    write_config,
    write_discovery_config,
)

pytestmark = [
    pytest.mark.integration,
]


def visible_input(responses):
    def read(prompt=""):
        print(prompt, end="")
        return next(responses)

    return read


def test_emsctl_config_discovery_prefers_canonical_config(tmp_path, monkeypatch):
    patch_emsctl_base(monkeypatch, tmp_path)
    write_discovery_config(tmp_path / "config.json", "runtime-state.json")
    write_discovery_config(
        tmp_path / "config" / "config.json",
        "data/runtime-state.json",
    )

    args = config_args()
    selected = emsctl.resolve_config_path(args)
    config = emsctl.load_config(selected)

    assert selected == str(tmp_path / "config" / "config.json")
    assert emsctl.resolve_runtime_path(args, config) == str(
        tmp_path / "data" / "runtime-state.json"
    )


def test_backup_create_output_dir_overrides_default(tmp_path):
    output_dir = tmp_path / "explicit-backups"

    result = run_emsctl(
        tmp_path,
        "backup",
        "create",
        "--output-dir",
        str(output_dir),
    )

    assert result.returncode == 0, result.stderr
    archives = list(output_dir.glob("ems-config-manual-*.tar.gz"))
    assert len(archives) == 1
    assert f"  {archives[0]}" in result.stdout


def test_emsctl_config_discovery_falls_back_to_docker_config(tmp_path, monkeypatch):
    patch_emsctl_base(monkeypatch, tmp_path)
    write_discovery_config(
        tmp_path / "config" / "config.json",
        "data/runtime-state.json",
        auth_file="config/dashboard-auth.json",
    )

    args = config_args()
    selected = emsctl.resolve_config_path(args)
    config = emsctl.load_config(selected)

    assert selected == str(tmp_path / "config" / "config.json")
    assert emsctl.resolve_runtime_path(args, config) == str(
        tmp_path / "data" / "runtime-state.json"
    )
    assert emsctl.resolve_dashboard_auth_path(args, config) == str(
        tmp_path / "config" / "dashboard-auth.json"
    )


def test_emsctl_config_discovery_prefers_docker_config_in_container(
    tmp_path,
    monkeypatch,
):
    patch_emsctl_base(monkeypatch, tmp_path)
    write_discovery_config(tmp_path / "config.json", "runtime-state.json")
    write_discovery_config(
        tmp_path / "config" / "config.json",
        "data/runtime-state.json",
    )
    monkeypatch.setenv("EMS_IN_CONTAINER", "1")

    args = config_args()
    selected = emsctl.resolve_config_path(args)

    assert selected == str(tmp_path / "config" / "config.json")


def test_emsctl_explicit_config_wins(tmp_path, monkeypatch):
    patch_emsctl_base(monkeypatch, tmp_path)
    write_discovery_config(tmp_path / "config.json", "runtime-state.json")
    write_discovery_config(
        tmp_path / "config" / "config.json",
        "data/runtime-state.json",
    )
    custom_config = tmp_path / "custom.json"
    write_discovery_config(custom_config, "custom/runtime-state.json")

    args = config_args(config=str(custom_config))
    selected = emsctl.resolve_config_path(args)
    config = emsctl.load_config(selected)

    assert selected == str(custom_config)
    assert emsctl.resolve_runtime_path(args, config) == str(
        tmp_path / "custom" / "runtime-state.json"
    )


def test_emsctl_config_env_var_wins_when_no_explicit_config(tmp_path, monkeypatch):
    patch_emsctl_base(monkeypatch, tmp_path)
    write_discovery_config(tmp_path / "config.json", "runtime-state.json")
    env_config = tmp_path / "env.json"
    write_discovery_config(env_config, "env/runtime-state.json")
    monkeypatch.setenv("EMS_CONFIG_FILE", str(env_config))

    args = config_args()
    selected = emsctl.resolve_config_path(args)
    config = emsctl.load_config(selected)

    assert selected == str(env_config)
    assert emsctl.resolve_runtime_path(args, config) == str(
        tmp_path / "env" / "runtime-state.json"
    )


def test_emsctl_explicit_config_wins_over_env_var(tmp_path, monkeypatch):
    patch_emsctl_base(monkeypatch, tmp_path)
    env_config = tmp_path / "env.json"
    custom_config = tmp_path / "custom.json"
    write_discovery_config(env_config, "env/runtime-state.json")
    write_discovery_config(custom_config, "custom/runtime-state.json")
    monkeypatch.setenv("EMS_CONFIG_FILE", str(env_config))

    args = config_args(config=str(custom_config))
    selected = emsctl.resolve_config_path(args)
    config = emsctl.load_config(selected)

    assert selected == str(custom_config)
    assert emsctl.resolve_runtime_path(args, config) == str(
        tmp_path / "custom" / "runtime-state.json"
    )


def test_emsctl_runtime_state_comes_from_selected_config_not_existing_files(
    tmp_path,
    monkeypatch,
):
    patch_emsctl_base(monkeypatch, tmp_path)
    write_discovery_config(
        tmp_path / "config" / "config.json",
        "data/runtime-state.json",
    )
    (tmp_path / "runtime-state.json").write_text('{"sentinel": "root"}')
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "runtime-state.json").write_text('{"sentinel": "data"}')

    args = config_args()
    selected = emsctl.resolve_config_path(args)
    config = emsctl.load_config(selected)
    runtime_path = emsctl.resolve_runtime_path(args, config)

    assert runtime_path == str(data_dir / "runtime-state.json")


def test_emsctl_runtime_state_legacy_config_wins_over_existing_data_file(
    tmp_path,
    monkeypatch,
):
    patch_emsctl_base(monkeypatch, tmp_path)
    write_discovery_config(tmp_path / "config.json", "runtime-state.json")
    (tmp_path / "runtime-state.json").write_text('{"sentinel": "root"}')
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "runtime-state.json").write_text('{"sentinel": "data"}')

    args = config_args()
    selected = emsctl.resolve_config_path(args)
    config = emsctl.load_config(selected)
    runtime_path = emsctl.resolve_runtime_path(args, config)

    assert runtime_path == str(tmp_path / "runtime-state.json")


def test_emsctl_runtime_state_override_wins(tmp_path, monkeypatch):
    patch_emsctl_base(monkeypatch, tmp_path)
    write_discovery_config(
        tmp_path / "config" / "config.json",
        "data/runtime-state.json",
    )
    override = tmp_path / "override.json"

    args = config_args(runtime_state=str(override))
    selected = emsctl.resolve_config_path(args)
    config = emsctl.load_config(selected)

    assert emsctl.resolve_runtime_path(args, config) == str(override)


def test_emsctl_missing_runtime_state_path_falls_back_to_the_data_folder(
    tmp_path,
    monkeypatch,
):
    patch_emsctl_base(monkeypatch, tmp_path)
    write_discovery_config(tmp_path / "config.json")

    args = config_args()
    selected = emsctl.resolve_config_path(args)
    config = emsctl.load_config(selected)

    assert emsctl.resolve_runtime_path(args, config) == str(
        tmp_path / "data" / "runtime-state.json"
    )


def test_emsctl_dashboard_auth_path_comes_from_selected_config(
    tmp_path,
    monkeypatch,
):
    patch_emsctl_base(monkeypatch, tmp_path)
    write_discovery_config(
        tmp_path / "config.json",
        "runtime-state.json",
        auth_file="dashboard-auth.json",
    )
    write_discovery_config(
        tmp_path / "config" / "config.json",
        "data/runtime-state.json",
        auth_file="config/dashboard-auth.json",
    )

    args = config_args()
    selected = emsctl.resolve_config_path(args)
    config = emsctl.load_config(selected)

    assert selected == str(tmp_path / "config" / "config.json")
    assert emsctl.resolve_dashboard_auth_path(args, config) == str(
        tmp_path / "config" / "dashboard-auth.json"
    )


def test_emsctl_dashboard_auth_override_wins(tmp_path, monkeypatch):
    patch_emsctl_base(monkeypatch, tmp_path)
    write_discovery_config(
        tmp_path / "config" / "config.json",
        "data/runtime-state.json",
        auth_file="config/dashboard-auth.json",
    )
    override = tmp_path / "manual-auth.json"

    args = config_args(dashboard_auth=str(override))
    selected = emsctl.resolve_config_path(args)
    config = emsctl.load_config(selected)

    assert emsctl.resolve_dashboard_auth_path(args, config) == str(override)


def test_emsctl_status_uses_docker_config_without_root_config(
    tmp_path,
    monkeypatch,
    capsys,
):
    patch_emsctl_base(monkeypatch, tmp_path)
    write_discovery_config(
        tmp_path / "config" / "config.json",
        "data/runtime-state.json",
    )

    assert emsctl.main(["status"]) == 0

    output = capsys.readouterr()
    payload = json.loads(output.out)
    assert payload["runtime_state_path"] == str(
        tmp_path / "data" / "runtime-state.json"
    )
    assert (tmp_path / "data" / "runtime-state.json").exists()
    assert not (tmp_path / "runtime-state.json").exists()


def test_emsctl_no_args_prints_quick_help_without_runtime_write(tmp_path):
    result = run_emsctl_no_args(tmp_path)

    assert result.returncode == 0, result.stderr
    assert "interactive" in result.stdout
    assert "examples" in result.stdout
    assert "Common commands" in result.stdout
    assert "Usage:" in result.stdout
    assert "Diagnostics:" in result.stdout
    assert "Runtime control:" in result.stdout
    assert "Dashboard:" in result.stdout
    assert "More help:" in result.stdout
    assert_diagnose_help_discovery(result.stdout)
    assert_diagnose_option_flags(result.stdout)
    assert not (tmp_path / "runtime-state.json").exists()


def test_emsctl_help_contains_common_examples(tmp_path):
    result = run_emsctl(tmp_path, "--help")

    assert result.returncode == 0, result.stderr
    assert "Common examples" in result.stdout
    assert "python3 emsctl.py interactive" in result.stdout
    assert "python3 emsctl.py examples" in result.stdout
    assert "python3 emsctl.py completion bash" in result.stdout
    assert_diagnose_help_discovery(result.stdout)
    assert "--password" not in result.stdout
    assert not (tmp_path / "runtime-state.json").exists()


def test_emsctl_system_help_contains_system_action(tmp_path):
    result = run_emsctl(tmp_path, "system", "--help")

    assert result.returncode == 0, result.stderr
    assert "max-power" in result.stdout
    assert "python3 emsctl.py system disable" in result.stdout
    assert not (tmp_path / "runtime-state.json").exists()


def test_emsctl_examples_prints_cookbook_without_runtime_write(tmp_path):
    result = run_emsctl(tmp_path, "examples")

    assert result.returncode == 0, result.stderr
    assert "python3 emsctl.py interactive" in result.stdout
    assert "System runtime control" in result.stdout
    assert "python3 emsctl.py device WR1 offgrid eco" in result.stdout
    assert "python3 emsctl.py dashboard auth-status" in result.stdout
    assert_diagnose_help_discovery(result.stdout)
    assert "python3 emsctl.py diagnose --control-quality --sample-seconds 60" in result.stdout
    assert "python3 emsctl.py diagnose --quality --json" in result.stdout
    assert "python3 emsctl.py diagnose --support-bundle --output /tmp/ems-support.zip" in result.stdout
    assert "docker compose exec ems python3 emsctl.py diagnose" in result.stdout
    assert "docker compose exec ems python3 emsctl.py diagnose --control" in result.stdout
    assert "docker compose exec ems python3 emsctl.py diagnose --control-quality --sample-seconds 60" in result.stdout
    assert "docker compose exec ems python3 emsctl.py diagnose --support-bundle" in result.stdout
    assert not (tmp_path / "runtime-state.json").exists()


def test_emsctl_completion_bash_contains_commands_and_configured_device(tmp_path):
    result = run_emsctl(tmp_path, "completion", "bash")

    assert result.returncode == 0, result.stderr
    assert "status settings get set system device winter ac-charge battery-care frost-recorder full-charge-assist schedule forecast dashboard influx diagnose grid-meter backup config interactive menu examples completion help" in result.stdout
    assert "set-password change-password disable-auth auth-status" in result.stdout
    assert "off eco standard" in result.stdout
    assert "output input" in result.stdout
    assert "WR1" in result.stdout
    assert not (tmp_path / "runtime-state.json").exists()


def test_completion_offers_every_top_level_command_the_parser_has():
    parser = emsctl.build_parser()
    subcommands = next(
        action.choices
        for action in parser._actions
        if isinstance(action, argparse._SubParsersAction)
    )
    assert set(subcommands) == set(emsctl.TOP_LEVEL_COMMANDS)
    script = emsctl.completion_script_bash({})
    assert "|grid-meter|" in script


COMMAND_FIRST_WORDS = emsctl.command_completion_words(emsctl.build_parser())
DEVICE_VALUE_WORDS = emsctl.device_value_words()
SHELLS = ("bash", "zsh")
ZSH_STUBS = """\
_values() { print -rl -- ${(M)@[2,-1]:#${words[CURRENT]}*} }
_describe() { print -rl -- ${(M)${(@P)2}:#${words[CURRENT]}*} }
_files() { print -rl -- ${words[CURRENT]}*(N) }
compdef() { : }
"""


def require_shell(shell):
    """Skip without ``shell`` on a developer's machine; CI installs every shell the completion supports."""

    if shutil.which(shell) is None:
        if os.environ.get("CI"):
            pytest.fail(f"{shell} is not installed; CI must run the {shell} completion tests")
        pytest.skip(f"{shell} is not installed")


def offered(shell, *words, config=None, cwd=None):
    """The words ``shell`` offers for ``emsctl <words>``, the last of them the one being typed."""

    require_shell(shell)
    line = " ".join(shlex.quote(word) for word in ("emsctl", *words))
    if shell == "bash":
        program = "\n".join(
            (
                emsctl.completion_script_bash(config or {}),
                f"COMP_WORDS=({line})",
                f"COMP_CWORD={len(words)}",
                "_emsctl_py_completion",
                'printf "%s\\n" "${COMPREPLY[@]}"',
            )
        )
    else:
        program = "\n".join(
            (
                ZSH_STUBS,
                emsctl.completion_script_zsh(config or {}),
                f"words=({line})",
                f"CURRENT={len(words) + 1}",
                "_emsctl_py",
            )
        )
    result = subprocess.run(
        [shell, "-f" if shell == "zsh" else "--norc", "-c", program],
        capture_output=True,
        text=True,
        check=True,
        cwd=cwd,
    )
    return {word for word in result.stdout.splitlines() if word}


def test_the_completion_reads_the_first_word_of_each_command_from_its_parser():
    assert COMMAND_FIRST_WORDS["system"] == list(emsctl.SYSTEM_ACTIONS)
    assert COMMAND_FIRST_WORDS["backup"] == list(emsctl.BACKUP_ACTIONS)
    assert COMMAND_FIRST_WORDS["ac-charge"] == ["enable", "disable", "status"]
    assert COMMAND_FIRST_WORDS["battery-care"] == [
        "enable",
        "disable",
        "summer-full",
        "winter-full",
        "pv-only",
        "min-discharge",
        "pv-margin",
        "pv-margin-min",
        "status",
    ]
    assert COMMAND_FIRST_WORDS["winter"] == ["enable", "disable", "status"]
    assert COMMAND_FIRST_WORDS["dashboard"] == ["set-password", "change-password", "disable-auth", "auth-status"]
    assert COMMAND_FIRST_WORDS["config"] == ["init", "upgrade", "migrate-zendure-mqtt"]
    assert COMMAND_FIRST_WORDS["completion"] == ["bash", "zsh"]
    assert {"list", "status", "pause", "resume", "add", "move", "skip"} <= set(COMMAND_FIRST_WORDS["schedule"])
    assert {"influx", "grid-meter"} <= set(COMMAND_FIRST_WORDS)
    assert "stack" not in COMMAND_FIRST_WORDS
    assert not {"device", "status", "diagnose", "help"} & set(COMMAND_FIRST_WORDS)


def test_the_completion_reads_the_values_of_each_device_action_from_its_command():
    assert DEVICE_VALUE_WORDS["offgrid"] == ["off", "eco", "standard"]
    assert DEVICE_VALUE_WORDS["ac-mode"] == ["output", "input"]
    assert DEVICE_VALUE_WORDS["ac-charge"] == ["on", "off"]
    assert DEVICE_VALUE_WORDS["ac-discharge"] == ["on", "off"]
    assert DEVICE_VALUE_WORDS["ac-charge-power"] == ["max"]
    assert DEVICE_VALUE_WORDS["fan"] == ["auto", "1", "2", "off", "unmanaged"]
    assert set(DEVICE_VALUE_WORDS) == {
        "offgrid", "ac-mode", "ac-charge", "ac-discharge", "ac-charge-power",
        *(s.command for s in device_settings.SETTINGS),
    }


@pytest.mark.parametrize("action", sorted(DEVICE_VALUE_WORDS))
def test_every_device_value_the_completion_offers_is_one_the_command_accepts(action):
    for word in DEVICE_VALUE_WORDS[action]:
        runtime_commands.validate_command("device", action, word, device="WR1")


def test_the_global_options_the_completion_skips_are_the_ones_that_take_a_value():
    parser = emsctl.build_parser()
    taking_a_value = {
        option
        for action in parser._actions
        if action.option_strings and action.nargs != 0
        for option in action.option_strings
    }

    assert taking_a_value == set(emsctl.GLOBAL_VALUE_OPTIONS)


@pytest.mark.parametrize("shell", SHELLS)
def test_the_first_word_offers_the_commands(shell):
    assert set(emsctl.TOP_LEVEL_COMMANDS) <= offered(shell, "")


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("command", sorted(COMMAND_FIRST_WORDS))
def test_each_command_completes_what_it_takes_first(shell, command):
    assert offered(shell, command, "") == set(COMMAND_FIRST_WORDS[command])


COMPLETION_CONFIG = {
    "devices": [{"name": "WR1", "ip": "192.0.2.20", "sn": "SN-TEST-0001"}],
    "grid_meter": {"type": "shelly", "ip": "192.0.2.10"},
}


@pytest.mark.parametrize("shell", SHELLS)
def test_set_completes_every_operating_value_by_name(shell):
    assert offered(shell, "set", "", config=COMPLETION_CONFIG) == set(settings_cli.setting_names(["WR1"]))
    assert offered(shell, "set", "system.output_control.ramp_u", config=COMPLETION_CONFIG) == {
        "system.output_control.ramp_up_w_per_cycle",
    }


@pytest.mark.parametrize("shell", SHELLS)
def test_get_completes_operating_and_installation_names(shell):
    words = offered(shell, "get", "", config=COMPLETION_CONFIG)

    assert set(settings_cli.setting_names(["WR1"])) <= words
    assert {"grid_meter.ip", "devices.WR1.ip", "dashboard.enabled"} <= words
    assert not [word for word in words if "_comment" in word or "devices[]" in word]


@pytest.mark.parametrize("shell", SHELLS)
def test_settings_completes_its_groups(shell):
    assert offered(shell, "settings", "", config=COMPLETION_CONFIG) == {
        "system", *runtime_commands.SECTION_FIELDS, "devices", "devices.WR1",
    }


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize(
    ("name", "words"),
    [
        ("system.enabled", {"on", "off"}),
        ("system.output_control.filter_method", {"median_ema"}),
        ("devices.WR1.fan", set(DEVICE_VALUE_WORDS["fan"])),
        ("devices.WR1.ac_charge_power_w", {"max"}),
        ("system.deadband", set()),
        ("winter.months", set()),
    ],
)
def test_set_completes_the_fixed_words_a_value_takes(shell, name, words):
    assert offered(shell, "set", name, "", config=COMPLETION_CONFIG) == words


def test_every_value_word_the_completion_offers_is_one_set_accepts():
    runtime = {"devices": {"WR1": {}}}
    for words, names in settings_cli.value_words(["WR1"]).items():
        for name in names:
            setting = settings_cli.find_setting(name, runtime)
            for word in words:
                payload = {setting.key: settings_cli.parsed(setting, word)}
                if setting.scope == "system":
                    runtime_commands.validate_system_values(payload)
                elif setting.scope == "devices":
                    runtime_commands.validate_device_values(setting.device, payload)
                else:
                    runtime_commands.validate_section_values(setting.scope, payload)


@pytest.mark.parametrize("shell", SHELLS)
def test_the_command_is_found_after_the_global_options_and_their_values(shell):
    assert offered(shell, "--config", "config", "ac-charge", "") == {"enable", "disable", "status"}
    assert offered(shell, "--runtime-state", "state.json", "--config", "c.json", "") >= set(emsctl.TOP_LEVEL_COMMANDS)


@pytest.mark.parametrize("shell", SHELLS)
def test_a_global_option_s_value_completes_file_names(shell, tmp_path):
    (tmp_path / "config.json").write_text("{}")
    (tmp_path / "my config.json").write_text("{}")
    (tmp_path / "x[1].json").write_text("{}")

    assert offered(shell, "--config", "con", cwd=tmp_path) == {"config.json"}
    assert offered(shell, "--config", "c.json", "--runtime-state", "", cwd=tmp_path) == {
        "config.json",
        "my config.json",
        "x[1].json",
    }


@pytest.mark.parametrize("shell", SHELLS)
def test_nothing_is_offered_where_a_value_is_typed(shell):
    assert offered(shell, "system", "max-power", "") == set()
    assert offered(shell, "winter", "enable", "") == set()
    assert offered(shell, "device", "WR1", "max-power", "600", "") == set()


@pytest.mark.parametrize("shell", SHELLS)
def test_device_completes_configured_names_then_their_actions(shell):
    config = {"devices": [{"name": "WR1"}, {"name": "light"}, {"name": "WR:2"}, {"name": "a=b"}, {"name": "Süd"}]}

    assert offered(shell, "device", "", config=config) == {"WR1", "light"}
    assert offered(shell, "device", "light", "", config=config) == set(emsctl.DEVICE_ACTIONS)


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("action", sorted(DEVICE_VALUE_WORDS))
def test_a_device_action_completes_the_values_it_takes(shell, action):
    assert offered(shell, "device", "WR1", action, "") == set(DEVICE_VALUE_WORDS[action])


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("action", sorted(set(emsctl.DEVICE_ACTIONS) - set(DEVICE_VALUE_WORDS)))
def test_a_device_action_with_a_free_value_or_none_completes_nothing(shell, action):
    assert offered(shell, "device", "WR1", action, "") == set()


def test_bash_completion_keeps_the_shell_s_variables():
    program = "\n".join(
        (
            emsctl.completion_script_bash({}),
            "i=KEEP",
            "COMP_WORDS=(emsctl system '')",
            "COMP_CWORD=2",
            "_emsctl_py_completion",
            'printf "%s" "$i"',
        )
    )
    result = subprocess.run(["bash", "--norc", "-c", program], capture_output=True, text=True, check=True)

    assert result.stdout == "KEEP"


def test_the_sourced_zsh_completion_registers_itself(tmp_path):
    require_shell("zsh")
    script = tmp_path / "emsctl.zsh"
    script.write_text(emsctl.completion_script_zsh({}))
    program = f"compdef() {{ print -r -- \"compdef $*\" }}\nsource {shlex.quote(str(script))}\n"
    result = subprocess.run(["zsh", "-f", "-c", program], capture_output=True, text=True, check=True)

    assert result.stdout.strip() == "compdef _emsctl_py emsctl.py emsctl"


def test_the_zsh_completion_installed_as_a_function_file_completes_on_its_first_call(tmp_path):
    require_shell("zsh")
    (tmp_path / "_emsctl").write_text(emsctl.completion_script_zsh({}))
    program = "\n".join(
        (
            ZSH_STUBS.replace("compdef() { : }", "compdef() { print -r -- registered }"),
            f"fpath=({shlex.quote(str(tmp_path))} $fpath)",
            "autoload -Uz _emsctl",
            "words=(emsctl ac-charge '')",
            "CURRENT=3",
            "_emsctl",
        )
    )
    result = subprocess.run(["zsh", "-f", "-c", program], capture_output=True, text=True, check=True)

    assert set(result.stdout.split()) == {"enable", "disable", "status"}


def test_emsctl_completion_zsh_contains_commands_and_configured_device(tmp_path):
    result = run_emsctl(tmp_path, "completion", "zsh")

    assert result.returncode == 0, result.stderr
    assert "commands=(status settings get set system device winter ac-charge battery-care frost-recorder full-charge-assist schedule forecast dashboard influx diagnose grid-meter backup config interactive menu examples completion help)" in result.stdout
    assert "devices=(WR1)" in result.stdout
    assert not (tmp_path / "runtime-state.json").exists()


def test_emsctl_examples_and_completion_do_not_modify_existing_runtime_state(tmp_path):
    runtime_path = tmp_path / "runtime-state.json"
    runtime_path.write_text('{"sentinel": true}\n')
    before = runtime_path.read_text()

    commands = [
        ("examples",),
        ("completion", "bash"),
        ("completion", "zsh"),
        ("diagnose",),
        ("diagnose", "--json"),
    ]

    for command in commands:
        result = run_emsctl(tmp_path, *command)
        assert result.returncode == 0, result.stderr
        assert runtime_path.read_text() == before


def test_emsctl_interactive_status_path(tmp_path):
    result = run_emsctl(tmp_path, "interactive", input_text="status\nquit\n")

    assert result.returncode == 0, result.stderr
    assert "EMS Control CLI interactive mode" in result.stdout
    assert "runtime_state_path" in result.stdout
    assert "WR1" in result.stdout
    assert "Bye." in result.stdout


def test_emsctl_interactive_device_offgrid_edit(tmp_path):
    result = run_emsctl(
        tmp_path,
        "interactive",
        input_text="device-offgrid\nWR1\neco\nquit\n",
    )

    assert result.returncode == 0, result.stderr
    assert "updated " in result.stdout
    assert runtime_state(tmp_path)["devices"]["WR1"]["offgrid_socket_mode"] == "eco"


def test_emsctl_interactive_invalid_choice_does_not_traceback(tmp_path):
    result = run_emsctl(tmp_path, "interactive", input_text="not-a-choice\nquit\n")

    assert result.returncode == 0, result.stderr
    assert "ERROR: invalid choice" in result.stdout
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "runtime-state.json").exists()


def test_emsctl_interactive_invalid_numeric_does_not_modify_state(tmp_path):
    assert run_emsctl(tmp_path, "status").returncode == 0
    before = (tmp_path / "runtime-state.json").read_text()

    result = run_emsctl(
        tmp_path,
        "interactive",
        input_text="system-max-power\nnot-a-number\nquit\n",
    )

    assert result.returncode == 0, result.stderr
    assert "ERROR: system max-power: max_total_power must be a whole number" in result.stdout
    assert "Traceback" not in result.stderr
    assert (tmp_path / "runtime-state.json").read_text() == before


def test_emsctl_status_creates_runtime_state_from_config(tmp_path):
    result = run_emsctl(tmp_path, "status")

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["runtime_state_path"] == str(tmp_path / "runtime-state.json")
    assert payload["state"]["system"]["max_total_power"] == 900
    assert payload["state"]["devices"]["WR1"]["pv_priority_factor"] == 1.1
    assert (tmp_path / "runtime-state.json").exists()


def test_emsctl_device_help_contains_ac_mode(tmp_path):
    result = run_emsctl(tmp_path, "device", "--help")

    assert result.returncode == 0, result.stderr
    assert "ac-mode [output|input]" in result.stdout
    assert "ac-charge-power WATTS" in result.stdout
    assert "python3 emsctl.py device WR1 ac-mode output" in result.stdout
    assert "python3 emsctl.py device WR1 ac-charge-power 200" in result.stdout
    assert not (tmp_path / "runtime-state.json").exists()


def test_emsctl_updates_system_device_and_sections(tmp_path):
    commands = [
        ("system", "disable"),
        ("system", "max-power", "650"),
        ("device", "WR1", "max-power", "500"),
        ("device", "WR1", "offgrid", "eco"),
        ("device", "WR1", "ac-mode", "input"),
        ("device", "WR1", "ac-charge-power", "200"),
        ("winter", "enable"),
    ]

    for command in commands:
        result = run_emsctl(tmp_path, *command)
        assert result.returncode == 0, result.stderr
        if len(command) > 2 and command[2] == "ac-charge-power":
            assert result.stdout == "Set WR1 AC charge power to 200 W.\n"
        else:
            assert result.stdout.startswith("updated ")

    state = runtime_state(tmp_path)
    assert state["system"]["enabled"] is False
    assert state["system"]["max_total_power"] == 650
    assert state["devices"]["WR1"]["max_power"] == 500
    assert state["devices"]["WR1"]["offgrid_socket_mode"] == "eco"
    assert state["devices"]["WR1"]["runtime_role"] == "ac_input"
    assert state["devices"]["WR1"]["runtime_role_reason"] == "emsctl"
    assert state["devices"]["WR1"]["ac_charge_power_w"] == 200
    assert state["winter"]["enabled"] is True


def test_emsctl_rejects_invalid_values_without_modifying_state(tmp_path):
    assert run_emsctl(tmp_path, "status").returncode == 0
    before = (tmp_path / "runtime-state.json").read_text()

    invalid_commands = [
        ("system", "loop-interval", "0"),
        ("system", "max-power", "-1"),
        ("device", "WR1", "offgrid", "invalid"),
        ("device", "WR1", "ac-mode", "invalid"),
        ("device", "WR1", "ac-charge-power", "-1"),
        ("device", "WR1", "ac-charge-power", "200.5"),
        ("device", "UNKNOWN", "disable"),
        ("device", "UNKNOWN", "ac-charge-power", "200"),
        ("device", "WR1", "max-power", "nan"),
    ]

    for command in invalid_commands:
        result = run_emsctl(tmp_path, *command)
        assert result.returncode != 0
        assert "ERROR:" in result.stderr
        assert (tmp_path / "runtime-state.json").read_text() == before


def test_emsctl_device_ac_mode_output_and_status(tmp_path):
    result = run_emsctl(tmp_path, "device", "WR1", "ac-mode", "output")

    assert result.returncode == 0, result.stderr
    state = runtime_state(tmp_path)
    assert state["devices"]["WR1"]["runtime_role"] == "ac_output"
    assert state["devices"]["WR1"]["runtime_role_reason"] == "emsctl"

    result = run_emsctl(tmp_path, "device", "WR1", "ac-mode")
    payload = json.loads(result.stdout)

    assert result.returncode == 0, result.stderr
    assert payload["device"] == "WR1"
    assert payload["runtime_role"] == "ac_output"
    assert payload["command"] == "output"
    assert payload["desired_ac_mode"] == 2
    assert payload["output_control_allowed"] is True


def test_emsctl_device_ac_mode_input_writes_runtime_state_only(tmp_path):
    result = run_emsctl(tmp_path, "device", "WR1", "ac-mode", "input")

    assert result.returncode == 0, result.stderr
    state = runtime_state(tmp_path)
    assert state["devices"]["WR1"]["runtime_role"] == "ac_input"
    assert state["devices"]["WR1"]["runtime_role_reason"] == "emsctl"


def test_emsctl_device_ac_charge_power_writes_runtime_state(tmp_path):
    result = run_emsctl(tmp_path, "device", "WR1", "ac-charge-power", "200")

    assert result.returncode == 0, result.stderr
    assert result.stdout == "Set WR1 AC charge power to 200 W.\n"
    state = runtime_state(tmp_path)
    assert state["devices"]["WR1"]["ac_charge_power_w"] == 200

    result = run_emsctl(tmp_path, "device", "WR1", "ac-charge-power", "0")

    assert result.returncode == 0, result.stderr
    assert result.stdout == "Set WR1 AC charge power to 0 W.\n"
    state = runtime_state(tmp_path)
    assert state["devices"]["WR1"]["ac_charge_power_w"] == 0

    result = run_emsctl(tmp_path, "device", "WR1", "ac-charge-power", "max")

    assert result.returncode == 0, result.stderr
    assert result.stdout == "Set WR1 AC charge power to the device's maximum.\n"
    state = runtime_state(tmp_path)
    assert state["devices"]["WR1"]["ac_charge_power_w"] is None


def test_emsctl_ac_charge_power_preserves_runtime_role(tmp_path):
    assert run_emsctl(tmp_path, "device", "WR1", "ac-mode", "input").returncode == 0

    result = run_emsctl(tmp_path, "device", "WR1", "ac-charge-power", "200")

    assert result.returncode == 0, result.stderr
    state = runtime_state(tmp_path)
    assert state["devices"]["WR1"]["runtime_role"] == "ac_input"
    assert state["devices"]["WR1"]["runtime_role_reason"] == "emsctl"
    assert state["devices"]["WR1"]["ac_charge_power_w"] == 200


def test_emsctl_winter_status_prints_only_winter_state(tmp_path):
    result = run_emsctl(tmp_path, "winter", "status")

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert set(payload["state"]) == {"winter"}
    assert payload["state"]["winter"]["enabled"] is False
    assert payload["state"]["winter"]["months"] == [10, 11, 12, 1, 2, 3]
    assert payload["state"]["winter"]["winter_min_soc"] == 40


def test_emsctl_dashboard_set_status_change_and_disable_auth(tmp_path):
    result = run_emsctl(
        tmp_path,
        "dashboard",
        "set-password",
        "--password",
        "first-password",
        "--confirm-password",
        "first-password",
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "dashboard-auth.json").exists()
    assert "first-password" not in (tmp_path / "dashboard-auth.json").read_text()

    result = run_emsctl(tmp_path, "dashboard", "auth-status")
    assert result.returncode == 0
    assert "Dashboard auth: configured" in result.stdout

    result = run_emsctl(
        tmp_path,
        "dashboard",
        "change-password",
        "--current-password",
        "first-password",
        "--new-password",
        "second-password",
        "--confirm-password",
        "second-password",
    )
    assert result.returncode == 0, result.stderr

    result = run_emsctl(tmp_path, "dashboard", "disable-auth", "--yes")
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "dashboard-auth.json").exists()


def test_emsctl_dashboard_rejects_mismatch_and_wrong_current_password(tmp_path):
    result = run_emsctl(
        tmp_path,
        "dashboard",
        "set-password",
        "--password",
        "first-password",
        "--confirm-password",
        "mismatch",
    )
    assert result.returncode != 0
    assert "confirmation does not match" in result.stderr

    result = run_emsctl(
        tmp_path,
        "dashboard",
        "set-password",
        "--password",
        "first-password",
        "--confirm-password",
        "first-password",
    )
    assert result.returncode == 0, result.stderr

    result = run_emsctl(
        tmp_path,
        "dashboard",
        "change-password",
        "--current-password",
        "wrong",
        "--new-password",
        "second-password",
        "--confirm-password",
        "second-password",
    )
    assert result.returncode != 0
    assert "current dashboard password is incorrect" in result.stderr


def test_config_init_dry_run_does_not_write_file(tmp_path):
    config_path = tmp_path / "guided.json"

    result = subprocess.run(
        [
            sys.executable,
            str(EMSCTL),
            "--config",
            str(config_path),
            "config",
            "init",
            "--dry-run",
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "Dry run: config preview follows" in result.stdout
    assert not config_path.exists()


def test_config_init_missing_config_creates_valid_config_when_confirmed(
    tmp_path,
    monkeypatch,
):
    patch_emsctl_base(monkeypatch, tmp_path)
    shutil.copy(ROOT / "config" / "config.template.json", tmp_path / "config.template.json")
    config_path = tmp_path / "config.json"
    responses = iter([
        "y",
        "1",
        "192.0.2.50",
        "2",
        "",
        "192.0.2.100",
        "SN100",
        "",
        "",
        "",
        "",
        "",
        "",
        "192.0.2.101",
        "SN101",
        "",
        "",
        "",
        "",
        "",
        "900",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "y",
    ])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(responses))

    code = emsctl.main(["--config", str(config_path), "config", "init"])

    assert code == 0
    created = json.loads(config_path.read_text())
    assert created["grid_meter"]["type"] == "shelly"
    assert created["grid_meter"]["ip"] == "192.0.2.50"
    assert [device["name"] for device in created["devices"]] == ["WR1", "WR2"]
    assert created["devices"][0]["ip"] == "192.0.2.100"
    assert created["devices"][1]["sn"] == "SN101"
    assert created["system"]["max_total_power"] == 900


def test_config_init_fresh_creates_standard_config_layout(tmp_path, monkeypatch):
    patch_emsctl_base(monkeypatch, tmp_path)
    shutil.copy(ROOT / "config" / "config.template.json", tmp_path / "config.template.json")

    code = emsctl.main(["config", "init", "--yes", "--analytics"])

    assert code == 0
    standard = tmp_path / "config" / "config.json"
    assert standard.exists()
    assert (tmp_path / "config").is_dir()
    assert not (tmp_path / "config.json").exists()


def test_config_init_standard_layout_does_not_warn_about_legacy(
    tmp_path,
    monkeypatch,
    capsys,
):
    patch_emsctl_base(monkeypatch, tmp_path)
    shutil.copy(ROOT / "config" / "config.template.json", tmp_path / "config.template.json")

    code = emsctl.main(["config", "init", "--dry-run"])

    output = capsys.readouterr()
    assert code == 0
    assert "Legacy root config.json detected." not in output.out


def test_config_init_template_config_uses_first_run_continue_wording(
    tmp_path,
    monkeypatch,
    capsys,
):
    patch_emsctl_base(monkeypatch, tmp_path)
    shutil.copy(ROOT / "config" / "config.template.json", tmp_path / "config.template.json")
    config_path = tmp_path / "config.json"
    shutil.copy(ROOT / "config" / "config.template.json", config_path)
    monkeypatch.setattr("builtins.input", visible_input(iter(["n"])))

    code = emsctl.main(["--config", str(config_path), "config", "init"])

    output = capsys.readouterr()
    assert code == 0
    assert "This config still looks like the default template." in output.out
    assert "The setup assistant will fill it with your answers." in output.out
    assert "Continue? [Y/n]" in output.out


def test_config_init_required_placeholders_are_not_prompt_defaults(
    monkeypatch,
    capsys,
):
    responses = iter(["", "REAL_SN"])
    monkeypatch.setattr("builtins.input", visible_input(responses))

    value = config_init_mod.ask_text(
        "Device 1 serial number",
        "YOUR_SN",
        required=True,
    )

    output = capsys.readouterr()
    assert value == "REAL_SN"
    assert "Device 1 serial number [YOUR_SN]" not in output.out
    assert "Device 1 serial number: " in output.out
    assert "Please enter a value." in output.out


def test_config_init_yes_rejects_template_placeholders(tmp_path):
    config_path = tmp_path / "config.json"
    shutil.copy(ROOT / "config" / "config.template.json", config_path)

    result = run_emsctl(tmp_path, "config", "init", "--yes")

    assert result.returncode == 2
    assert "Grid meter IP address is required" in result.stderr


def test_config_init_edited_config_preserves_unknown_keys(tmp_path, monkeypatch):
    patch_emsctl_base(monkeypatch, tmp_path)
    shutil.copy(ROOT / "config" / "config.template.json", tmp_path / "config.template.json")
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({
        "custom_top": {"keep": True},
        "system": {"max_total_power": 777, "min_output_limit": 40},
        "grid_meter": {
            "type": "shelly",
            "ip": "192.0.2.10",
            "custom_meter": "keep",
        },
        "devices": [{
            "name": "REAL",
            "ip": "192.0.2.20",
            "sn": "REAL_SN",
            "custom_device": "keep",
        }],
    }))

    code = emsctl.main([
        "--config",
        str(config_path),
        "config",
        "init",
        "--yes",
        "--no-backup",
    ])

    assert code == 0
    updated = json.loads(config_path.read_text())
    assert updated["custom_top"] == {"keep": True}
    assert updated["grid_meter"]["custom_meter"] == "keep"
    assert updated["devices"][0]["custom_device"] == "keep"
    assert updated["devices"][0]["name"] == "REAL"
    assert updated["system"]["max_total_power"] == 777


def test_config_init_cleans_stale_grid_meter_fields_when_switching_type(
    tmp_path,
    monkeypatch,
):
    patch_emsctl_base(monkeypatch, tmp_path)
    shutil.copy(ROOT / "config" / "config.template.json", tmp_path / "config.template.json")
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({
        "system": {"max_total_power": 777, "min_output_limit": 40},
        "grid_meter": {
            "type": "tasmota_http",
            "url": "http://tasmota.local/cm?cmnd=Status%2010",
            "power_path": "StatusSNS.SML.Power_curr",
            "custom_meter": "keep",
        },
        "devices": [{
            "name": "REAL",
            "ip": "192.0.2.20",
            "sn": "REAL_SN",
        }],
    }))
    responses = iter(["y", "1", "192.0.2.50", *([""] * 18), "y", "n"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(responses))

    code = emsctl.main(["--config", str(config_path), "config", "init"])

    assert code == 0
    updated = json.loads(config_path.read_text())
    assert updated["grid_meter"]["type"] == "shelly"
    assert updated["grid_meter"]["ip"] == "192.0.2.50"
    assert "url" not in updated["grid_meter"]
    assert "power_path" not in updated["grid_meter"]
    assert "mqtt" not in updated["grid_meter"]
    assert updated["grid_meter"]["custom_meter"] == "keep"


def test_config_init_edited_config_asks_for_backup_by_default(
    tmp_path,
    monkeypatch,
    capsys,
):
    patch_emsctl_base(monkeypatch, tmp_path)
    shutil.copy(ROOT / "config" / "config.template.json", tmp_path / "config.template.json")
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({
        "custom": True,
        "system": {
            "enabled": True,
            "max_total_power": 900,
            "min_output_limit": 35,
        },
        "dashboard": {"enabled": True},
        "winter": {"enabled": False},
        "battery_full_charge_assist": {"enabled": False},
        "influxdb": {"enabled": False},
        "ha": {"enabled": False},
        "grid_meter": {"type": "shelly", "ip": "192.0.2.10"},
        "devices": [{
            "name": "WR1",
            "ip": "192.0.2.20",
            "sn": "REAL_SN",
            "max_power": 800,
            "pv_kwp": 1.0,
            "battery_kwh": 1.0,
            "min_soc": 15,
            "max_soc": 100,
        }],
    }))
    responses = iter(["y", *([""] * 21), "y", "n"])
    monkeypatch.setattr("builtins.input", visible_input(responses))

    code = emsctl.main(["--config", str(config_path), "config", "init"])

    output = capsys.readouterr()
    assert code == 0
    assert "Existing config detected." in output.out
    assert "Create backup before writing? [Y/n]" in output.out


def test_config_init_noninteractive_edited_config_requires_backup_policy(tmp_path):
    config_path = tmp_path / "config.json"
    write_config(config_path)

    result = run_emsctl(tmp_path, "config", "init", "--yes")

    assert result.returncode == 2
    assert "--backup or --no-backup" in result.stderr


def test_config_init_grid_meter_choices_are_runtime_supported():
    assert config_init_mod.SUPPORTED_GRID_METER_TYPES == (
        "shelly",
        "shelly_3em_gen1",
        "ecotracker",
        "homewizard_p1",
        "powerfox_poweropti",
        "dsmr_p1_tcp",
        "zendure_grid_meter_http",
        "tasmota_http",
        "zendure_smartmeter_d0",
        "mqtt",
        "e3dc_modbus",
        "sunspec_modbus",
        "huawei_sun2000_modbus",
        "sungrow_sh_modbus",
        "carlo_gavazzi_em24_modbus",
        "victron_gx_modbus",
        "smart_me_modbus",
        "iammeter_wem3080t_modbus",
        "wibeee_modbus",
        "tibber_pulse_bridge",
        # Backward-compatible local-HTTP aliases accepted from existing configs;
        # both share the generic Zendure local-HTTP reader.
        "zendure_smartmeter_3ct_http",
        "zendure_smartmeter_d0_http",
    )


def _menu_number(meter_type):
    return str([choice for choice, _ in config_init_mod.GRID_METER_CHOICES].index(meter_type) + 1)


def test_config_init_zendure_smartmeter_d0_generates_mqtt_topic(monkeypatch):
    responses = iter([
        _menu_number("zendure_smartmeter_d0"),
        "mqtt.local",
        "",
        "",
        "D0SN",
        "y",
        "10",
    ])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(responses))
    monkeypatch.setattr(config_init_mod.getpass, "getpass", lambda prompt: "")

    result = config_init_mod.ask_grid_meter({})

    assert result == {
        "type": "zendure_smartmeter_d0",
        "mqtt": {
            "host": "mqtt.local",
            "port": 1883,
            "username": "",
            "password": "",
            "topic": "Zendure/sensor/D0SN/totalPower",
            "payload_format": "number",
            "max_age_seconds": 10,
        },
    }


def test_config_init_generic_mqtt_keeps_advanced_payload_flow(monkeypatch):
    responses = iter([
        _menu_number("mqtt"),
        "mqtt.local",
        "",
        "",
        "meter/grid",
        "json",
        "power.total",
        "",
        "",
        "10",
    ])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(responses))
    monkeypatch.setattr(config_init_mod.getpass, "getpass", lambda prompt: "")

    result = config_init_mod.ask_grid_meter({})

    assert result == {
        "type": "mqtt",
        "mqtt": {
            "host": "mqtt.local",
            "port": 1883,
            "username": "",
            "password": "",
            "topic": "meter/grid",
            "payload_format": "json",
            "value_path": "power.total",
            "max_age_seconds": 10,
        },
    }


def test_config_init_mqtt_password_prompt_keeps_default_without_exposing_it(
    monkeypatch,
    capsys,
):
    password = "super-secret-mqtt-password"
    responses = iter(["", "", "", "", "", "", "", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(responses))

    def press_enter(prompt):
        print(prompt, end="")
        return ""

    monkeypatch.setattr(config_init_mod.getpass, "getpass", press_enter)
    result = config_init_mod.ask_grid_meter({
        "type": "mqtt",
        "mqtt": {
            "host": "mqtt.local",
            "port": 1883,
            "username": "meter",
            "password": password,
            "topic": "meter/grid",
            "payload_format": "number",
            "max_age_seconds": 15,
        },
    })

    output = capsys.readouterr()
    assert result["mqtt"]["password"] == password
    assert password not in output.out + output.err
    assert "configured, press Enter to keep" in output.out


def test_config_init_mqtt_new_password_is_stored_without_being_printed(
    monkeypatch,
    capsys,
):
    password = "new-super-secret-mqtt-password"
    responses = iter([_menu_number("mqtt"), "mqtt.local", "", "", "meter/grid", "", "", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(responses))
    monkeypatch.setattr(
        config_init_mod.getpass,
        "getpass",
        lambda prompt: password,
    )

    result = config_init_mod.ask_grid_meter({})

    output = capsys.readouterr()
    assert result["mqtt"]["password"] == password
    assert password not in output.out + output.err


def test_config_init_dry_run_redacts_a_token_left_in_an_old_ha_section(tmp_path):
    config_path = tmp_path / "config.json"
    write_config(config_path)
    config = json.loads(config_path.read_text())
    config["ha"]["enabled"] = True
    config["ha"]["token"] = "super-secret-token"
    config_path.write_text(json.dumps(config))

    result = run_emsctl(tmp_path, "config", "init", "--dry-run")

    assert result.returncode == 0, result.stderr
    assert "super-secret-token" not in result.stdout
    assert "<redacted>" in result.stdout


def test_config_init_dry_run_redacts_mqtt_password(tmp_path):
    config_path = tmp_path / "config.json"
    write_config(config_path)
    config = json.loads(config_path.read_text())
    config["grid_meter"] = {
        "type": "mqtt",
        "mqtt": {
            "host": "mqtt.local",
            "port": 1883,
            "username": "meter",
            "password": "super-secret-mqtt-password",
            "topic": "meter/grid",
            "payload_format": "number",
            "max_age_seconds": 15,
        },
    }
    config_path.write_text(json.dumps(config))

    result = run_emsctl(tmp_path, "config", "init", "--dry-run")

    assert result.returncode == 0, result.stderr
    assert "super-secret-mqtt-password" not in result.stdout
    assert "<redacted>" in result.stdout


def write_upgrade_candidate(path):
    path.write_text(json.dumps({
        "ha": {"enabled": True},
        "system": {
            "enabled": True,
            "max_total_power": 800,
            "max_device_power": 800,
            "deadband": 10,
        },
        "devices": [],
        "shelly": {"ip": "192.168.1.50"},
    }))


def write_current_config_with_outdated_comment(path):
    template_text = (ROOT / "config" / "config.template.json").read_text()
    config = json.loads(template_text)
    config["devices"] = []
    config["system"]["_comment"] = "Outdated system comment."
    layout = cfg._extract_template_layout(template_text)
    cfg.write_config_json_atomic(str(path), config, layout=layout)
    return config


def prepare_config_upgrade_base(tmp_path, monkeypatch):
    patch_emsctl_base(monkeypatch, tmp_path)
    shutil.copy(ROOT / "config" / "config.template.json", tmp_path / "config.template.json")
    config_path = tmp_path / "config.json"
    write_upgrade_candidate(config_path)
    return config_path


def prepare_config_upgrade_with_outdated_comment(tmp_path, monkeypatch):
    config_path = prepare_config_upgrade_base(tmp_path, monkeypatch)
    config = json.loads(config_path.read_text())
    config["system"]["_comment"] = "Outdated system comment."
    config_path.write_text(json.dumps(config))
    return config_path


def test_config_upgrade_dry_run_reports_missing_keys(tmp_path):
    config_path = tmp_path / "config.json"
    write_upgrade_candidate(config_path)

    result = run_emsctl(tmp_path, "config", "upgrade", "--dry-run")

    assert result.returncode == 0, result.stderr
    assert "Config upgrade plan:" in result.stdout
    assert "Schema migrations:" in result.stdout
    assert "1 -> 2" in result.stdout
    assert "2 -> 3" in result.stdout
    assert "dashboard.animation_mode" in result.stdout
    assert "grid_meter.ip" in result.stdout
    assert "Refresh defaults (still at a default a later release replaced):" in result.stdout
    assert "  system.deadband: 10 -> 2" in result.stdout
    assert (
        "Only values listed under Schema migrations or Refresh defaults will be overwritten."
        in result.stdout
    )
    assert "Missing keys will be added from config.template.json." in result.stdout
    assert "Review live-write settings before restarting EMS." in result.stdout


def test_config_upgrade_calls_a_current_config_without_the_defaults_revision_up_to_date(tmp_path):
    config_path = tmp_path / "config.json"
    template_text = (ROOT / "config" / "config.template.json").read_text()
    current = json.loads(template_text)
    current["devices"] = []
    current.pop("config_defaults_revision")
    cfg.write_config_json_atomic(str(config_path), current, layout=cfg._extract_template_layout(template_text))
    before = config_path.read_text()

    result = run_emsctl(tmp_path, "config", "upgrade", "--dry-run")

    assert result.returncode == 0, result.stderr
    assert "Config is already up to date." in result.stdout
    assert config_path.read_text() == before


def test_config_upgrade_dry_run_rejects_missing_config(tmp_path, monkeypatch, capsys):
    missing = tmp_path / "missing.json"
    calls = []
    monkeypatch.setattr(
        emsctl.backup_mod,
        "create_config_backup",
        lambda *args, **kwargs: calls.append(kwargs),
    )

    code = emsctl.main([
        "--config",
        str(missing),
        "config",
        "upgrade",
        "--dry-run",
    ])

    output = capsys.readouterr()
    assert code != 0
    assert not missing.exists()
    assert calls == []
    assert f"config file does not exist: {missing}" in output.err
    assert "Copy config.template.json first" in output.err


def test_config_upgrade_apply_rejects_missing_config(tmp_path, monkeypatch, capsys):
    missing = tmp_path / "missing.json"
    calls = []
    monkeypatch.setattr(
        emsctl.backup_mod,
        "create_config_backup",
        lambda *args, **kwargs: calls.append(kwargs),
    )

    code = emsctl.main([
        "--config",
        str(missing),
        "config",
        "upgrade",
        "--yes",
        "--no-backup",
    ])

    output = capsys.readouterr()
    assert code != 0
    assert not missing.exists()
    assert calls == []
    assert f"config file does not exist: {missing}" in output.err
    assert "Copy config.template.json first" in output.err


def test_config_upgrade_dry_run_does_not_write_file(tmp_path):
    config_path = tmp_path / "config.json"
    write_upgrade_candidate(config_path)
    original = config_path.read_text()

    result = run_emsctl(tmp_path, "config", "upgrade", "--dry-run")

    assert result.returncode == 0, result.stderr
    assert config_path.read_text() == original


def test_config_upgrade_interactive_offers_backup_before_write(
    tmp_path,
    monkeypatch,
):
    config_path = prepare_config_upgrade_base(tmp_path, monkeypatch)
    calls = []

    def fake_backup(*args, **kwargs):
        calls.append(kwargs)
        return str(tmp_path / "backup" / "ems-config-manual-test.tar.gz")

    responses = iter(["y", "y", "n"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: next(responses))
    monkeypatch.setattr(emsctl.backup_mod, "create_config_backup", fake_backup)

    code = emsctl.main(["--config", str(config_path), "config", "upgrade"])

    assert code == 0
    assert calls
    assert json.loads(config_path.read_text())["config_schema_version"] == 3


def test_config_upgrade_interactive_can_write_without_backup(
    tmp_path,
    monkeypatch,
    capsys,
):
    config_path = prepare_config_upgrade_base(tmp_path, monkeypatch)
    calls = []

    responses = iter(["y", "n"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: next(responses))
    monkeypatch.setattr(
        emsctl.backup_mod,
        "create_config_backup",
        lambda *args, **kwargs: calls.append(kwargs),
    )

    code = emsctl.main(["--config", str(config_path), "config", "upgrade"])

    assert code == 0
    assert calls == []
    output = capsys.readouterr().out
    assert "Only values listed under Schema migrations or Refresh defaults will be overwritten." in output
    assert "Missing keys will be added from config.template.json." in output
    assert "Review live-write settings before restarting EMS." in output
    assert "Continuing without backup" in output
    written = json.loads(config_path.read_text())
    assert written["config_schema_version"] == 3
    assert (written["config_defaults_revision"], written["system"]["deadband"]) == (DEFAULTS_REVISION, 2)


def test_config_upgrade_uses_existing_backup_tool_when_selected(
    tmp_path,
    monkeypatch,
):
    config_path = prepare_config_upgrade_base(tmp_path, monkeypatch)
    calls = []

    def fake_backup(config, **kwargs):
        calls.append((config, kwargs))
        return str(tmp_path / "backup" / "ems-config-manual-test.tar.gz")

    monkeypatch.setattr(emsctl.backup_mod, "create_config_backup", fake_backup)

    code = emsctl.main([
        "--config",
        str(config_path),
        "config",
        "upgrade",
        "--yes",
        "--backup",
    ])

    assert code == 0
    assert calls
    assert calls[0][1]["backup_purpose"] == "manual"


def test_config_upgrade_aborts_if_selected_backup_fails(tmp_path, monkeypatch):
    config_path = prepare_config_upgrade_base(tmp_path, monkeypatch)
    original = config_path.read_text()

    def fail_backup(*args, **kwargs):
        raise emsctl.backup_mod.BackupError("boom")

    monkeypatch.setattr(emsctl.backup_mod, "create_config_backup", fail_backup)

    code = emsctl.main([
        "--config",
        str(config_path),
        "config",
        "upgrade",
        "--yes",
        "--backup",
    ])

    assert code == 1
    assert config_path.read_text() == original


def test_config_upgrade_noninteractive_requires_explicit_backup_policy(tmp_path):
    config_path = tmp_path / "config.json"
    write_upgrade_candidate(config_path)
    original = config_path.read_text()

    result = run_emsctl(tmp_path, "config", "upgrade", "--yes")

    assert result.returncode == 2
    assert "--backup or --no-backup" in result.stderr
    assert config_path.read_text() == original


def test_config_upgrade_noninteractive_with_backup_uses_backup_tool(
    tmp_path,
    monkeypatch,
):
    config_path = prepare_config_upgrade_base(tmp_path, monkeypatch)
    calls = []

    monkeypatch.setattr(
        emsctl.backup_mod,
        "create_config_backup",
        lambda config, **kwargs: calls.append(kwargs)
        or str(tmp_path / "backup" / "ems-config-manual-test.tar.gz"),
    )

    code = emsctl.main([
        "--config",
        str(config_path),
        "config",
        "upgrade",
        "--yes",
        "--backup",
    ])

    assert code == 0
    assert calls
    assert json.loads(config_path.read_text())["config_schema_version"] == 3


def test_config_upgrade_noninteractive_no_backup_writes_without_backup(
    tmp_path,
    monkeypatch,
    capsys,
):
    config_path = prepare_config_upgrade_base(tmp_path, monkeypatch)
    calls = []

    monkeypatch.setattr(
        emsctl.backup_mod,
        "create_config_backup",
        lambda *args, **kwargs: calls.append(kwargs),
    )

    code = emsctl.main([
        "--config",
        str(config_path),
        "config",
        "upgrade",
        "--yes",
        "--no-backup",
    ])

    assert code == 0
    assert calls == []
    assert "Continuing without backup" in capsys.readouterr().out
    assert json.loads(config_path.read_text())["config_schema_version"] == 3


def test_encrypted_backup_inspect_and_restore_accept_stdin_password(tmp_path):
    backup_dir = tmp_path / "backups"
    password = "stdin-backup-password"
    (tmp_path / "data").mkdir()
    install = {"EMS_INSTALL_DIR": str(tmp_path)}

    create = run_emsctl(
        tmp_path,
        "backup",
        "create",
        "--type",
        "config",
        "--output-dir",
        str(backup_dir),
        "--password",
        input_text=f"{password}\n{password}\n",
        env=install,
    )
    assert create.returncode == 0, create.stderr
    assert password not in create.stdout + create.stderr
    archive = next(backup_dir.glob("*.tar.gz.enc"))

    inspect = run_emsctl(
        tmp_path,
        "backup",
        "inspect",
        str(archive),
        input_text=f"{password}\n",
        env=install,
    )
    assert inspect.returncode == 0, inspect.stderr
    assert "encrypted:  True" in inspect.stdout
    assert password not in inspect.stdout + inspect.stderr

    restore = run_emsctl(
        tmp_path,
        "backup",
        "restore",
        str(archive),
        "--dry-run",
        "--on-conflict",
        "keep",
        "--no-rollback",
        input_text=f"{password}\n",
        env=install,
    )
    assert restore.returncode == 0, restore.stderr
    assert "Dry run: no files were changed" in restore.stdout
    assert password not in restore.stdout + restore.stderr

    wrong = run_emsctl(
        tmp_path,
        "backup",
        "restore",
        str(archive),
        "--dry-run",
        "--on-conflict",
        "keep",
        "--no-rollback",
        input_text="wrong-password\n",
        env=install,
    )
    assert wrong.returncode != 0
    assert "incorrect password or corrupted backup" in wrong.stderr


def strip_comment_keys(value):
    if isinstance(value, dict):
        return {
            key: strip_comment_keys(item)
            for key, item in value.items()
            if not key.startswith("_comment")
        }
    if isinstance(value, list):
        return [strip_comment_keys(item) for item in value]
    return value


def test_config_upgrade_dry_run_reports_comment_only_changes(tmp_path):
    template = json.loads((ROOT / "config" / "config.template.json").read_text())
    config = strip_comment_keys(template)
    config["devices"] = []
    (tmp_path / "config.json").write_text(json.dumps(config))

    result = run_emsctl(tmp_path, "config", "upgrade", "--dry-run")

    assert result.returncode == 0, result.stderr
    assert "Config is already up to date." not in result.stdout
    assert "Add explanatory comments:" in result.stdout


def test_config_upgrade_dry_run_reports_outdated_comments(tmp_path):
    config_path = tmp_path / "config.json"
    original = write_current_config_with_outdated_comment(config_path)

    result = run_emsctl(tmp_path, "config", "upgrade", "--dry-run")

    assert result.returncode == 0, result.stderr
    assert "Outdated comment entries: 1" in result.stdout
    assert json.loads(config_path.read_text()) == original


def test_config_upgrade_yes_does_not_refresh_outdated_comments(tmp_path):
    config_path = tmp_path / "config.json"
    write_current_config_with_outdated_comment(config_path)

    result = run_emsctl(
        tmp_path,
        "config",
        "upgrade",
        "--yes",
        "--no-backup",
    )

    assert result.returncode == 0, result.stderr
    assert "Refresh explanatory comments" not in result.stdout
    assert json.loads(config_path.read_text())["system"]["_comment"] == (
        "Outdated system comment."
    )


def test_config_upgrade_interactive_refreshes_comments_without_second_backup(
    tmp_path,
    monkeypatch,
    capsys,
):
    config_path = prepare_config_upgrade_with_outdated_comment(tmp_path, monkeypatch)
    backups = []
    writes = []
    original_write = cfg.write_config_json_atomic

    def fake_write(path, data, *, layout=None):
        writes.append(data)
        original_write(path, data, layout=layout)

    responses = iter(["y", "n", "y"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: next(responses))
    monkeypatch.setattr(
        emsctl,
        "create_upgrade_backup",
        lambda args, config: backups.append(config)
        or (str(tmp_path / "backup.tar.gz"), "ok"),
    )
    monkeypatch.setattr(emsctl.config_mod, "write_config_json_atomic", fake_write)

    code = emsctl.main(["--config", str(config_path), "config", "upgrade"])

    assert code == 0
    assert backups == []
    assert len(writes) == 1
    output = capsys.readouterr().out
    assert "Refresh explanatory comments as part of this upgrade?" in output
    assert "Continuing without backup. Existing config.json will be modified." in output
    assert "Backup created" not in output
    assert "Refreshed explanatory comments: 1" in output
    upgraded = json.loads(config_path.read_text())
    template = json.loads((ROOT / "config" / "config.template.json").read_text())
    assert upgraded["config_schema_version"] == 3
    assert upgraded["system"]["_comment"] == template["system"]["_comment"]


def test_config_upgrade_interactive_creates_one_backup_before_combined_write(
    tmp_path,
    monkeypatch,
):
    config_path = prepare_config_upgrade_with_outdated_comment(tmp_path, monkeypatch)
    events = []
    original_write = cfg.write_config_json_atomic

    def fake_backup(args, config):
        events.append(("backup", config.get("config_schema_version")))
        return str(tmp_path / "backup.tar.gz"), "ok"

    def fake_write(path, data, *, layout=None):
        events.append(("write", data.get("config_schema_version")))
        original_write(path, data, layout=layout)

    responses = iter(["y", "y", "y"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: next(responses))
    monkeypatch.setattr(emsctl, "create_upgrade_backup", fake_backup)
    monkeypatch.setattr(emsctl.config_mod, "write_config_json_atomic", fake_write)

    code = emsctl.main(["--config", str(config_path), "config", "upgrade"])

    assert code == 0
    assert events == [("backup", None), ("write", 3)]
    upgraded = json.loads(config_path.read_text())
    template = json.loads((ROOT / "config" / "config.template.json").read_text())
    assert upgraded["config_schema_version"] == 3
    assert upgraded["system"]["_comment"] == template["system"]["_comment"]


def test_config_upgrade_interactive_refreshes_comment_only_without_backup(
    tmp_path,
    monkeypatch,
    capsys,
):
    patch_emsctl_base(monkeypatch, tmp_path)
    shutil.copy(ROOT / "config" / "config.template.json", tmp_path / "config.template.json")
    config_path = tmp_path / "config.json"
    write_current_config_with_outdated_comment(config_path)
    backups = []
    prompts = []

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    responses = iter(["y", "n"])
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt: prompts.append(prompt) or next(responses),
    )
    monkeypatch.setattr(
        emsctl,
        "create_upgrade_backup",
        lambda args, config: backups.append(config)
        or (str(tmp_path / "backup.tar.gz"), "ok"),
    )

    code = emsctl.main(["--config", str(config_path), "config", "upgrade"])

    assert code == 0
    assert backups == []
    output = capsys.readouterr().out
    assert "Refresh explanatory comments from template?" in output
    assert any(
        "Create config backup before refreshing comments? [y/n]" in prompt
        for prompt in prompts
    )
    assert (
        "Continuing without backup. Existing config.json comments will be modified."
        in output
    )
    assert "Backup created" not in output
    assert "Refreshed explanatory comments: 1" in output
    refreshed = json.loads(config_path.read_text())
    template = json.loads((ROOT / "config" / "config.template.json").read_text())
    assert refreshed["system"]["_comment"] == template["system"]["_comment"]


def test_config_upgrade_interactive_refreshes_comment_only_with_backup(
    tmp_path,
    monkeypatch,
    capsys,
):
    patch_emsctl_base(monkeypatch, tmp_path)
    shutil.copy(ROOT / "config" / "config.template.json", tmp_path / "config.template.json")
    config_path = tmp_path / "config.json"
    write_current_config_with_outdated_comment(config_path)
    backups = []

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    responses = iter(["y", "y"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(responses))
    monkeypatch.setattr(
        emsctl,
        "create_upgrade_backup",
        lambda args, config: backups.append(config)
        or (str(tmp_path / "backup.tar.gz"), "ok"),
    )

    code = emsctl.main(["--config", str(config_path), "config", "upgrade"])

    assert code == 0
    assert len(backups) == 1
    output = capsys.readouterr().out
    assert "Backup created" in output
    assert "Refreshed explanatory comments: 1" in output
    refreshed = json.loads(config_path.read_text())
    template = json.loads((ROOT / "config" / "config.template.json").read_text())
    assert refreshed["system"]["_comment"] == template["system"]["_comment"]


def test_config_upgrade_interactive_comment_only_aborts_on_backup_prompt(
    tmp_path,
    monkeypatch,
    capsys,
):
    patch_emsctl_base(monkeypatch, tmp_path)
    shutil.copy(ROOT / "config" / "config.template.json", tmp_path / "config.template.json")
    config_path = tmp_path / "config.json"
    original = write_current_config_with_outdated_comment(config_path)
    backups = []

    def fake_input(prompt):
        if "before refreshing comments" in prompt:
            raise EOFError
        return "y"

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", fake_input)
    monkeypatch.setattr(
        emsctl,
        "create_upgrade_backup",
        lambda args, config: backups.append(config)
        or (str(tmp_path / "backup.tar.gz"), "ok"),
    )

    code = emsctl.main(["--config", str(config_path), "config", "upgrade"])

    assert code == 0
    assert backups == []
    output = capsys.readouterr().out
    assert "Aborted." in output
    assert "Refreshed explanatory comments" not in output
    assert json.loads(config_path.read_text()) == original


def test_config_upgrade_interactive_declines_comment_refresh(
    tmp_path,
    monkeypatch,
    capsys,
):
    config_path = prepare_config_upgrade_with_outdated_comment(tmp_path, monkeypatch)
    writes = []
    original_write = cfg.write_config_json_atomic

    def fake_write(path, data, *, layout=None):
        writes.append(data)
        original_write(path, data, layout=layout)

    responses = iter(["y", "n", "n"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: next(responses))
    monkeypatch.setattr(emsctl.config_mod, "write_config_json_atomic", fake_write)

    code = emsctl.main(["--config", str(config_path), "config", "upgrade"])

    assert code == 0
    assert len(writes) == 1
    output = capsys.readouterr().out
    assert "Refresh explanatory comments as part of this upgrade?" in output
    assert "Refreshed explanatory comments" not in output
    upgraded = json.loads(config_path.read_text())
    assert upgraded["config_schema_version"] == 3
    assert upgraded["system"]["_comment"] == "Outdated system comment."


def test_config_upgrade_future_schema_aborts_without_writing(tmp_path):
    config_path = tmp_path / "config.json"
    write_upgrade_candidate(config_path)
    config = json.loads(config_path.read_text())
    config["config_schema_version"] = 999
    config_path.write_text(json.dumps(config))
    original = config_path.read_text()

    result = run_emsctl(
        tmp_path,
        "config",
        "upgrade",
        "--yes",
        "--no-backup",
    )

    assert result.returncode == 2
    assert "newer EMS version" in result.stderr
    assert config_path.read_text() == original


def test_config_upgrade_restores_removed_dashboard_block(tmp_path):
    config = json.loads((ROOT / "config" / "config.template.json").read_text())
    config.pop("dashboard")
    config["devices"] = []
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(config))

    result = run_emsctl(
        tmp_path,
        "config",
        "upgrade",
        "--yes",
        "--no-backup",
    )

    assert result.returncode == 0, result.stderr
    upgraded = json.loads(config_path.read_text())
    assert upgraded["dashboard"]["animation_mode"] == "normal"
    assert "_comment" in upgraded["dashboard"]


def test_config_upgrade_restores_removed_normal_key(tmp_path):
    config = json.loads((ROOT / "config" / "config.template.json").read_text())
    config["devices"] = []
    config["dashboard"]["host"] = "127.0.0.1"
    config["dashboard"].pop("animation_mode")
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(config))

    result = run_emsctl(
        tmp_path,
        "config",
        "upgrade",
        "--yes",
        "--no-backup",
    )

    assert result.returncode == 0, result.stderr
    upgraded = json.loads(config_path.read_text())
    assert upgraded["dashboard"]["animation_mode"] == "normal"
    assert upgraded["dashboard"]["host"] == "127.0.0.1"


def test_config_upgrade_restores_removed_influx_key(tmp_path):
    config = json.loads((ROOT / "config" / "config.template.json").read_text())
    config["devices"] = []
    config["influxdb"]["enabled"] = True
    config["influxdb"].pop("raw_write_interval_seconds")
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(config))

    result = run_emsctl(
        tmp_path,
        "config",
        "upgrade",
        "--yes",
        "--no-backup",
    )

    assert result.returncode == 0, result.stderr
    upgraded = json.loads(config_path.read_text())
    assert upgraded["influxdb"]["raw_write_interval_seconds"] == 0
    assert upgraded["influxdb"]["enabled"] is True


def test_config_upgrade_enriches_existing_device(tmp_path):
    config = json.loads((ROOT / "config" / "config.template.json").read_text())
    config["devices"] = [{
        "name": "REAL",
        "ip": "192.0.2.55",
        "sn": "REAL_SN",
    }]
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(config))

    result = run_emsctl(
        tmp_path,
        "config",
        "upgrade",
        "--yes",
        "--no-backup",
    )

    assert result.returncode == 0, result.stderr
    device = json.loads(config_path.read_text())["devices"][0]
    assert device["name"] == "REAL"
    assert device["ip"] == "192.0.2.55"
    assert device["sn"] == "REAL_SN"
    assert device["max_power"] == 800
    assert "_comment_smart_mode" in device
    assert "_comment_soc" in device


def test_config_upgrade_is_idempotent_after_template_format_write(tmp_path):
    config_path = tmp_path / "config.json"
    write_upgrade_candidate(config_path)

    first = run_emsctl(
        tmp_path,
        "config",
        "upgrade",
        "--yes",
        "--no-backup",
    )
    assert first.returncode == 0, first.stderr
    after_first = config_path.read_text()

    second = run_emsctl(tmp_path, "config", "upgrade")

    assert second.returncode == 0, second.stderr
    assert "Config is already up to date." in second.stdout
    assert config_path.read_text() == after_first


def test_config_upgrade_preserves_config_permissions(tmp_path):
    config_path = tmp_path / "config.json"
    write_upgrade_candidate(config_path)
    config_path.chmod(0o600)

    result = run_emsctl(
        tmp_path,
        "config",
        "upgrade",
        "--yes",
        "--no-backup",
    )

    assert result.returncode == 0, result.stderr
    assert stat.S_IMODE(config_path.stat().st_mode) == 0o600


def test_interactive_menu_rereads_runtime_state_before_each_action(
    tmp_path, monkeypatch
):
    """Interleaving: the menu opens, the dashboard disables WR1, the menu saves."""

    write_config(tmp_path / "config.json")
    runtime_path = tmp_path / "runtime-state.json"
    run_emsctl(tmp_path, "system", "enable")
    config = emsctl.load_config(str(tmp_path / "config.json"))
    args = config_args(
        config=str(tmp_path / "config.json"), runtime_state=str(runtime_path)
    )

    def external_disable():
        data = json.loads(runtime_path.read_text())
        data["devices"]["WR1"]["enabled"] = False
        runtime_path.write_text(json.dumps(data))

    choices = iter(["status", "system-max-power", "quit"])

    def choose(title, options):
        choice = next(choices)
        if choice == "system-max-power":
            external_disable()
        return choice

    monkeypatch.setattr(emsctl, "prompt_choice", choose)
    monkeypatch.setattr(emsctl, "prompt_text", lambda label, default=None: "600")

    assert emsctl.run_interactive(args, config) == 0

    on_disk = runtime_state(tmp_path)
    assert on_disk["system"]["max_total_power"] == 600
    assert on_disk["devices"]["WR1"]["enabled"] is False


@pytest.mark.parametrize(
    "argv, message",
    [
        (["system", "loop-interval", "100000"], "between 1 and 3600"),
        (["system", "max-power", "99999"], "between 0 and 900"),
        (["system", "max-power", "inf"], "must be a whole number"),
        (["system", "max-power", "300.7"], "must be a whole number"),
        (["system", "grid-target-charge", "-201"], "between -200 and 200"),
        (["device", "WR1", "max-power", "5000"], "between 0 and 800"),
        (["device", "WR1", "pv-priority-factor", "1e300"], "between 0.01 and 100"),
        (["device", "WR1", "ac-charge-power", "99999"], "between 0 and 5000"),
    ],
)
def test_emsctl_runtime_edits_share_the_dashboard_bounds(tmp_path, argv, message):
    """emsctl and the dashboard are two writers of one validated value set."""

    assert run_emsctl(tmp_path, "status").returncode == 0
    before = (tmp_path / "runtime-state.json").read_text()

    result = run_emsctl(tmp_path, *argv)

    assert result.returncode != 0
    assert message in result.stdout + result.stderr
    assert "Traceback" not in result.stderr
    assert (tmp_path / "runtime-state.json").read_text() == before


@pytest.mark.parametrize(
    "action, key", [("grid-target-discharge", "grid_target_discharge_w"), ("grid-target-charge", "grid_target_charge_w")]
)
def test_emsctl_takes_a_negative_grid_target_as_export(tmp_path, action, key):
    assert run_emsctl(tmp_path, "status").returncode == 0

    result = run_emsctl(tmp_path, "system", action, "-10")

    assert result.returncode == 0, result.stdout + result.stderr
    assert runtime_state(tmp_path)["system"][key] == -10


@pytest.mark.parametrize(
    "argv", [["ac-mode", "input"], ["ac-charge-power", "300"]]
)
def test_emsctl_refuses_an_ac_role_an_mqtt_device_cannot_reconcile(tmp_path, argv):
    write_config(tmp_path / "config.json")
    config = json.loads((tmp_path / "config.json").read_text())
    config["devices"][0].update(
        {
            "type": "zendure_mqtt",
            "capabilities": {"write_output_limit": True},
            "mqtt": {"broker_ref": "home", "device_id": "D1"},
        }
    )
    (tmp_path / "config.json").write_text(json.dumps(config))
    assert run_emsctl(tmp_path, "status").returncode == 0

    result = run_emsctl(tmp_path, "device", "WR1", *argv)

    assert result.returncode != 0
    assert "connected over MQTT" in result.stdout + result.stderr
    assert "runtime_role" not in runtime_state(tmp_path)["devices"]["WR1"]


def test_disable_auth_keeps_the_shared_password_without_confirmation(tmp_path):
    auth = tmp_path / "dashboard-auth.json"
    auth.write_text("{}")

    refused = run_emsctl(
        tmp_path, "--dashboard-auth", str(auth), "dashboard", "disable-auth"
    )
    assert refused.returncode != 0
    assert "--yes" in refused.stdout + refused.stderr
    assert auth.exists()

    confirmed = run_emsctl(
        tmp_path, "--dashboard-auth", str(auth), "dashboard", "disable-auth", "--yes"
    )
    assert confirmed.returncode == 0, confirmed.stderr
    assert not auth.exists()


def test_a_mistyped_explicit_config_changes_nothing(tmp_path):
    result = run_emsctl(
        tmp_path, "--config", str(tmp_path / "conifg.json"), "system", "disable"
    )

    assert result.returncode == 2
    assert "config file does not exist" in result.stdout + result.stderr
    assert not (tmp_path / "runtime-state.json").exists()


@pytest.mark.parametrize("section", ["system", "ha", "winter"])
def test_a_null_config_section_is_an_error_message_not_a_traceback(
    tmp_path, section
):
    write_config(tmp_path / "config.json")
    config = json.loads((tmp_path / "config.json").read_text())
    config[section] = None
    (tmp_path / "config.json").write_text(json.dumps(config))

    result = run_emsctl(tmp_path, "status")

    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("argv", [["examples"], ["dashboard", "auth-status"]])
def test_a_missing_explicit_config_does_not_block_commands_that_write_no_runtime_state(
    tmp_path, argv
):
    result = run_emsctl(tmp_path, "--config", str(tmp_path / "absent.json"), *argv)

    assert "config file does not exist" not in result.stdout + result.stderr


def test_ac_charge_can_be_switched_off_at_runtime(tmp_path):
    """Stopping the EMS drawing from the grid must not need a restart."""

    assert run_emsctl(tmp_path, "status").returncode == 0

    assert run_emsctl(tmp_path, "ac-charge", "enable").returncode == 0
    assert runtime_state(tmp_path)["ac_charge_control"]["enabled"] is True

    assert run_emsctl(tmp_path, "ac-charge", "disable").returncode == 0
    assert runtime_state(tmp_path)["ac_charge_control"]["enabled"] is False

    status = run_emsctl(tmp_path, "ac-charge", "status")
    assert status.returncode == 0
    assert "ac_charge_control" in status.stdout


def test_the_full_charge_assist_can_be_switched_off_at_runtime(tmp_path):
    """Its plan is set in the Admin console; on and off is an emsctl command too."""

    assert run_emsctl(tmp_path, "full-charge-assist", "disable").returncode == 0
    assert runtime_state(tmp_path)["battery_full_charge_assist"]["enabled"] is False

    assert run_emsctl(tmp_path, "full-charge-assist", "enable").returncode == 0
    assert runtime_state(tmp_path)["battery_full_charge_assist"]["enabled"] is True

    status = run_emsctl(tmp_path, "full-charge-assist", "status")
    assert status.returncode == 0
    assert "battery_full_charge_assist" in status.stdout and "force_time" in status.stdout


def test_a_single_device_can_be_taken_out_of_charging(tmp_path):
    assert run_emsctl(tmp_path, "status").returncode == 0

    assert run_emsctl(tmp_path, "device", "WR1", "ac-charge", "on").returncode == 0
    assert runtime_state(tmp_path)["devices"]["WR1"]["ac_charge_enabled"] is True

    assert run_emsctl(tmp_path, "device", "WR1", "ac-charge", "off").returncode == 0
    assert runtime_state(tmp_path)["devices"]["WR1"]["ac_charge_enabled"] is False


def test_a_single_device_can_be_kept_from_supplying_the_house(tmp_path):
    assert run_emsctl(tmp_path, "status").returncode == 0
    assert runtime_state(tmp_path)["devices"]["WR1"]["ac_discharge_enabled"] is True

    assert run_emsctl(tmp_path, "device", "WR1", "ac-discharge", "off").returncode == 0
    assert runtime_state(tmp_path)["devices"]["WR1"]["ac_discharge_enabled"] is False
    assert runtime_state(tmp_path)["devices"]["WR1"]["ac_charge_enabled"] is True

    assert run_emsctl(tmp_path, "device", "WR1", "ac-discharge", "on").returncode == 0
    assert runtime_state(tmp_path)["devices"]["WR1"]["ac_discharge_enabled"] is True


def test_an_invalid_ac_charge_value_changes_nothing(tmp_path):
    assert run_emsctl(tmp_path, "status").returncode == 0
    before = (tmp_path / "runtime-state.json").read_text()

    result = run_emsctl(tmp_path, "device", "WR1", "ac-charge", "maybe")

    assert result.returncode != 0
    assert "'on' or 'off'" in result.stderr + result.stdout
    assert (tmp_path / "runtime-state.json").read_text() == before


def test_the_runtime_toggles_are_the_ones_admin_mirrors(tmp_path):
    """One whitelist, not two: Admin derives its mirror set from this one.

    A key writable here but absent from the mirror would let an Admin apply be a
    silent no-op against a runtime value that keeps winning.
    """

    from admin.config_runtime_overlap import DEVICE_FIELDS, SECTION_FIELDS

    assert "ac_charge_enabled" in DEVICE_FIELDS
    assert "ac_discharge_enabled" in DEVICE_FIELDS
    assert "enabled" in SECTION_FIELDS["ac_charge_control"]


def test_a_mistyped_explicit_config_stops_an_ac_charge_switch(tmp_path):
    result = run_emsctl(
        tmp_path, "--config", str(tmp_path / "conifg.json"), "ac-charge", "disable"
    )

    assert result.returncode == 2
    assert "config file does not exist" in result.stdout + result.stderr
    assert not (tmp_path / "runtime-state.json").exists()


def test_the_forecast_is_switched_with_emsctl_only_while_influxdb_is_on(tmp_path):
    """Without an action ``emsctl forecast`` shows; enable and disable go the runtime service's one path."""

    assert run_emsctl(tmp_path, "forecast", "enable").returncode == 0
    assert runtime_state(tmp_path)["forecast"]["enabled"] is True
    assert run_emsctl(tmp_path, "forecast", "disable").returncode == 0
    assert runtime_state(tmp_path)["forecast"]["enabled"] is False

    config_path = tmp_path / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["influxdb"] = {"enabled": False}
    config_path.write_text(json.dumps(config), encoding="utf-8")
    refused = run_emsctl(tmp_path, "forecast", "enable")
    assert refused.returncode != 0
    assert "forecast needs influxdb" in refused.stderr + refused.stdout
    assert runtime_state(tmp_path)["forecast"]["enabled"] is False

    assert run_emsctl(tmp_path, "forecast").stdout.startswith("Forecast: switched off")


def test_frost_recorder_status_names_the_file_the_recorder_writes_to(tmp_path, capsys):
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"storage": {"frost_trace_location": "path", "frost_trace_dir": str(tmp_path / "usb")}}))
    runtime_path = tmp_path / "runtime-state.json"
    common = ["--config", str(config_path), "--runtime-state", str(runtime_path)]

    assert emsctl.main([*common, "frost-recorder", "disable"]) == 0
    capsys.readouterr()
    assert emsctl.main([*common, "frost-recorder", "status"]) == 0
    shown = json.loads(capsys.readouterr().out)

    assert shown["state"]["diagnostics"] == {"frost_recorder": False}
    assert shown["frost_trace"] == str(tmp_path / "usb" / "frost-trace.jsonl")
    config_path.write_text(json.dumps({"storage": {"frost_trace_location": "path"}}))
    assert emsctl.main([*common, "frost-recorder", "status"]) == 0
    assert json.loads(capsys.readouterr().out)["frost_trace"] == str(tmp_path / "diagnostics" / "frost-trace.jsonl")


def test_emsctl_get_says_a_frost_place_held_in_the_runtime_state_is_used_until_config_json_names_one(tmp_path, capsys):
    config_path = tmp_path / "config.json"
    config_path.write_text("{}")
    runtime_path = tmp_path / "runtime-state.json"
    runtime_path.write_text(json.dumps({"diagnostics": {"frost_recorder": True, "frost_recorder_location": "disk"}}))

    assert emsctl.main(["--config", str(config_path), "--runtime-state", str(runtime_path), "get", "storage.frost_trace_location"]) == 0
    shown = capsys.readouterr().out

    assert "storage.frost_trace_location = disk" in shown
    assert "held under diagnostics.frost_recorder_location in the runtime state, where an earlier build kept it; the EMS uses it until config.json names one" in shown
    assert "a config upgrade moves it" not in shown

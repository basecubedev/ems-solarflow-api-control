# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""config init as the native setup's assistant.

At a terminal it reads each device's serial number and model from the device,
offers a read-only connection test and the dashboard password; it never asks
for an operating value a runtime state already holds; and it says at the end
which file holds which answers. Answers piped in get none of the terminal
steps and no network access.
"""

import argparse
import json

import emsctl
import pytest
import requests

from dashboard import auth as dashboard_auth
from ems import config_init
from ems.runtime_state import PLACEHOLDER_SEEDED_KEY, config_digest, last_good_runtime_state_path, request_runtime_reset

pytestmark = [pytest.mark.unit, pytest.mark.config]


class Response:
    def __init__(self, status_code=200, payload=None, text=None):
        self.status_code = status_code
        self._payload = payload
        self._text = text

    def json(self):
        if self._text is not None:
            return json.loads(self._text)
        return self._payload


def answers(monkeypatch, *replies):
    prompts = []
    pending = iter(replies)

    def read(prompt=""):
        prompts.append(prompt)
        return next(pending)

    monkeypatch.setattr("builtins.input", read)
    return prompts


def test_a_device_report_names_its_serial_and_catalogue_model(monkeypatch):
    calls = []

    def get(url, timeout):
        calls.append((url, timeout))
        return Response(payload={"sn": "SN-REPORTED", "product": "solarFlow800Pro2", "properties": {"electricLevel": 50}})

    monkeypatch.setattr(config_init.requests, "get", get)

    identity = config_init.read_device_identity("192.0.2.20")

    assert calls == [("http://192.0.2.20/properties/report", config_init.DEVICE_PROBE_TIMEOUT_SECONDS)]
    assert identity == config_init.DeviceIdentity("SN-REPORTED", "solarFlow800Pro2", "SolarFlow 800 Pro 2")
    assert config_init.identity_text(identity) == "SolarFlow 800 Pro 2, serial SN-REPORTED"


def test_a_product_the_catalogue_does_not_list_is_named_as_such():
    identity = config_init.DeviceIdentity("SN-1", "Mystery 9000", None)

    assert "product 'Mystery 9000', which the hardware catalogue does not list" in config_init.identity_text(identity)


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (requests.ConnectionError("refused"), "no answer (ConnectionError)"),
        (Response(status_code=404), "HTTP 404"),
        (Response(text="<html>"), "the answer is no JSON"),
        (Response(payload={"sn": "SN-1"}), "the answer is no Zendure device report"),
    ],
)
def test_an_address_that_answers_no_device_report_is_refused_with_the_reason(monkeypatch, answer, reason):
    def get(url, timeout):
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(config_init.requests, "get", get)

    with pytest.raises(config_init.DeviceProbeError, match=reason.replace("(", r"\(").replace(")", r"\)")):
        config_init.read_device_identity("192.0.2.20")


def _device_answers(monkeypatch, serial_answer=""):
    return answers(monkeypatch, "1", "WR1", "192.0.2.20", serial_answer, "", "", "", "", "")


def test_the_serial_the_device_reports_is_the_default_to_confirm(monkeypatch, capsys):
    monkeypatch.setattr(
        config_init, "read_device_identity",
        lambda host: config_init.DeviceIdentity("SN-REPORTED", "SolarFlow 800 Pro 2", "SolarFlow 800 Pro 2"),
    )
    prompts = _device_answers(monkeypatch)

    devices = config_init.ask_devices([], {}, probe=True)

    assert devices[0]["sn"] == "SN-REPORTED"
    assert "Found SolarFlow 800 Pro 2, serial SN-REPORTED." in capsys.readouterr().out
    assert any("serial number" in prompt and "SN-REPORTED" in prompt for prompt in prompts)


def test_a_serial_the_config_holds_otherwise_is_named(monkeypatch, capsys):
    monkeypatch.setattr(
        config_init, "read_device_identity",
        lambda host: config_init.DeviceIdentity("SN-REPORTED", "SolarFlow 800 Pro 2", "SolarFlow 800 Pro 2"),
    )
    _device_answers(monkeypatch)

    devices = config_init.ask_devices([{"name": "WR1", "ip": "192.0.2.20", "sn": "SN-OLD"}], {}, probe=True)

    assert devices[0]["sn"] == "SN-REPORTED"
    assert "The config holds serial SN-OLD; the device reports SN-REPORTED." in capsys.readouterr().out


def test_a_device_that_does_not_answer_leaves_the_serial_to_type(monkeypatch, capsys):
    def unreachable(host):
        raise config_init.DeviceProbeError("no answer (ConnectTimeout)")

    monkeypatch.setattr(config_init, "read_device_identity", unreachable)
    _device_answers(monkeypatch, serial_answer="SN-TYPED")

    devices = config_init.ask_devices([], {}, probe=True)

    assert devices[0]["sn"] == "SN-TYPED"
    assert "Could not read the device at 192.0.2.20: no answer (ConnectTimeout)." in capsys.readouterr().out


def test_without_probe_no_device_is_read(monkeypatch):
    def forbidden(host):
        raise AssertionError("read a device")

    monkeypatch.setattr(config_init, "read_device_identity", forbidden)
    _device_answers(monkeypatch, serial_answer="SN-TYPED")

    assert config_init.ask_devices([], {})[0]["sn"] == "SN-TYPED"


@pytest.mark.parametrize(
    ("terminal", "dry_run", "probe"),
    [(True, False, True), (False, False, False), (True, True, False)],
)
def test_devices_are_read_only_for_a_person_at_a_terminal(monkeypatch, tmp_path, terminal, dry_run, probe):
    seen = {}

    def apply_answers(base_config, template_config, **kwargs):
        seen.update(kwargs)
        return base_config

    monkeypatch.setattr(config_init, "at_terminal", lambda: terminal)
    monkeypatch.setattr(config_init, "apply_answers", apply_answers)
    monkeypatch.setattr(config_init, "render_redacted_config_json", lambda config, layout=None: "")
    answers(monkeypatch, "", "")

    config_init.run_config_init(
        config={}, config_exists=False, config_path=str(tmp_path / "config.json"),
        base_dir=str(emsctl.BASE_DIR), dry_run=dry_run,
    )

    assert seen["probe"] is probe


def test_no_operating_value_is_asked_once_a_runtime_state_holds_them(monkeypatch, capsys):
    config = {
        "system": {"max_total_power": 800, "min_output_limit": 35, "enabled": True},
        "winter": {"enabled": True},
        "battery_full_charge_assist": {"enabled": True},
    }
    prompts = answers(monkeypatch, "", "", "", "", "")

    config_init.apply_system_basics(config, operation_in_runtime=True)

    assert [prompt.split(" (")[0].split(" [")[0] for prompt in prompts] == [
        "Maximum total output power",
        "Dashboard enabled?",
        "Time zone",
        "Live files directory",
        "InfluxDB analytics enabled?",
    ]
    assert "emsctl set system.min_output_limit 10" in capsys.readouterr().out


def test_a_fresh_config_still_asks_the_operating_starting_values(monkeypatch):
    prompts = answers(monkeypatch, "", "", "", "", "", "", "", "", "")

    config_init.apply_system_basics({"system": {}, "winter": {}, "battery_full_charge_assist": {}})

    assert "Minimum output limit" in " ".join(prompts)
    assert "Winter mode enabled?" in " ".join(prompts)


def test_config_init_names_the_host_zone_the_admin_left_for_the_ems(monkeypatch, tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "host-timezone").write_text("Asia/Bangkok\n")
    monkeypatch.setattr("ems.paths.BASE_DIR", str(tmp_path))

    assert config_init._host_zone_name() == "Asia/Bangkok"


def _args(tmp_path):
    return argparse.Namespace(
        config=str(tmp_path / "config.json"),
        runtime_state=str(tmp_path / "runtime-state.json"),
        dashboard_auth=str(tmp_path / "dashboard-auth.json"),
        config_explicit=True,
    )


def test_a_runtime_state_holds_the_operating_values_unless_the_next_start_rebuilds_it(tmp_path):
    args = _args(tmp_path)
    runtime = tmp_path / "runtime-state.json"
    config = tmp_path / "config.json"
    config.write_text("{}")

    missing = emsctl.runtime_state_holds_operation(args, {})
    runtime.write_text(json.dumps({"system": {"enabled": True}}))
    held = emsctl.runtime_state_holds_operation(args, {})
    runtime.write_text(json.dumps({"system": {"enabled": True}, PLACEHOLDER_SEEDED_KEY: True}))
    seeded = emsctl.runtime_state_holds_operation(args, {})
    runtime.write_text(json.dumps({"system": {"enabled": True}}))
    request_runtime_reset(str(runtime), config_digest(config.read_bytes()))
    reset = emsctl.runtime_state_holds_operation(args, {})

    assert (missing, held, seeded, reset) == (False, True, False, False)


def test_a_last_good_copy_the_next_start_puts_back_holds_the_operating_values(tmp_path):
    args = _args(tmp_path)
    copy = tmp_path / "runtime-state.json"
    copy.write_text(json.dumps({"system": {"enabled": True}}))
    copy.rename(last_good_runtime_state_path(str(copy)))

    assert emsctl.runtime_state_holds_operation(args, {}) is True


@pytest.mark.parametrize(
    ("operation_in_runtime", "expected"),
    [
        (False, "are starting\n    values in the config: the first live EMS start moves them to"),
        (True, "every other operating value, taken at once. emsctl settings lists them"),
    ],
)
def test_the_assistant_says_which_file_holds_which_answers(capsys, operation_in_runtime, expected):
    config_init.print_value_homes("config/config.json", "data/runtime-state.json", operation_in_runtime=operation_in_runtime)

    out = capsys.readouterr().out
    assert "config/config.json: the grid meter, the devices" in out
    assert expected in out


def _written():
    return {
        "dashboard": {"enabled": True},
        "devices": [
            {"name": "WR1", "ip": "192.0.2.20", "sn": "SN-OLD"},
            {"name": "E3DC", "type": "e3dc_modbus", "ip": "192.0.2.30"},
        ],
    }


def test_at_a_terminal_the_follow_up_tests_the_connections_and_sets_the_password(monkeypatch, tmp_path, capsys):
    args = _args(tmp_path)
    meter_tests, reads = [], []
    monkeypatch.setattr(config_init, "at_terminal", lambda: True)
    answers(monkeypatch, "", "")
    monkeypatch.setattr(emsctl, "handle_grid_meter_command", lambda meter_args, config: meter_tests.append(meter_args) or 0)

    def read(host):
        reads.append(host)
        return config_init.DeviceIdentity("SN-REPORTED", "SolarFlow 800 Pro 2", "SolarFlow 800 Pro 2")

    monkeypatch.setattr(config_init, "read_device_identity", read)
    monkeypatch.setattr(emsctl.getpass, "getpass", lambda prompt="": "long-enough-password")

    emsctl.config_init_follow_up(args, _written(), operation_in_runtime=False)

    out = capsys.readouterr().out
    assert [(meter.action, meter.duration) for meter in meter_tests] == [("test", 5)]
    assert reads == ["192.0.2.20"]
    assert "Device WR1 at 192.0.2.20: SolarFlow 800 Pro 2, serial SN-REPORTED" in out
    assert "config.json holds serial SN-OLD" in out
    assert dashboard_auth.verify_password_file(tmp_path / "dashboard-auth.json", "long-enough-password")


def test_a_password_that_does_not_match_leaves_the_config_written(monkeypatch, tmp_path, capsys):
    passwords = iter(["first-password", "second-password"])
    monkeypatch.setattr(config_init, "at_terminal", lambda: True)
    answers(monkeypatch, "n", "")
    monkeypatch.setattr(emsctl.getpass, "getpass", lambda prompt="": next(passwords))

    emsctl.config_init_follow_up(_args(tmp_path), _written(), operation_in_runtime=False)

    assert "confirmation does not match. Set it later with" in capsys.readouterr().out
    assert not dashboard_auth.auth_configured(tmp_path / "dashboard-auth.json")


def test_yes_at_a_terminal_asks_nothing_and_reads_nothing(monkeypatch, tmp_path, capsys):
    def forbidden(*args, **kwargs):
        raise AssertionError("a terminal step ran")

    args = _args(tmp_path)
    args.yes = True
    monkeypatch.setattr(config_init, "at_terminal", lambda: True)
    monkeypatch.setattr(emsctl, "handle_grid_meter_command", forbidden)
    monkeypatch.setattr(config_init, "read_device_identity", forbidden)
    monkeypatch.setattr("builtins.input", forbidden)

    emsctl.config_init_follow_up(args, _written(), operation_in_runtime=False)

    assert "python3 emsctl.py settings" in capsys.readouterr().out


def test_input_ending_at_the_password_leaves_the_config_written(monkeypatch, tmp_path, capsys):
    def ended(prompt=""):
        raise EOFError

    monkeypatch.setattr(config_init, "at_terminal", lambda: True)
    answers(monkeypatch, "n", "")
    monkeypatch.setattr(emsctl.getpass, "getpass", ended)

    emsctl.config_init_follow_up(_args(tmp_path), _written(), operation_in_runtime=False)

    out = capsys.readouterr().out
    assert "Input ended; the config is written." in out
    assert "python3 emsctl.py settings" in out
    assert not dashboard_auth.auth_configured(tmp_path / "dashboard-auth.json")


def test_a_password_file_that_cannot_be_written_leaves_the_config_written(monkeypatch, tmp_path, capsys):
    def unwritable(path, password):
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(config_init, "at_terminal", lambda: True)
    answers(monkeypatch, "n", "")
    monkeypatch.setattr(emsctl.getpass, "getpass", lambda prompt="": "long-enough-password")
    monkeypatch.setattr(emsctl.dashboard_auth, "write_password_file", unwritable)

    emsctl.config_init_follow_up(_args(tmp_path), _written(), operation_in_runtime=False)

    out = capsys.readouterr().out
    assert "Permission denied" in out and "Set it later with" in out
    assert "python3 emsctl.py settings" in out


def test_answers_piped_in_get_no_test_and_no_password_prompt(monkeypatch, tmp_path, capsys):
    def forbidden(*args, **kwargs):
        raise AssertionError("a terminal step ran")

    monkeypatch.setattr(config_init, "at_terminal", lambda: False)
    monkeypatch.setattr(emsctl, "handle_grid_meter_command", forbidden)
    monkeypatch.setattr(config_init, "read_device_identity", forbidden)
    monkeypatch.setattr("builtins.input", forbidden)

    emsctl.config_init_follow_up(_args(tmp_path), _written(), operation_in_runtime=True)

    out = capsys.readouterr().out
    assert "Where the answers live:" in out
    assert "python3 emsctl.py settings" in out


def _answered(devices):
    from ems import config as cfg

    base = {"grid_meter": {"type": "shelly", "ip": "192.0.2.10"}, "devices": devices}
    template = cfg.build_config_upgrade_plan({}, None)["upgraded_config"]
    return config_init.apply_answers(base, template, noninteractive=True, installed=True)["devices"]


def test_config_init_keeps_switched_off_connections_and_mqtt_entries_where_they_stand():
    wr1 = {"name": "WR1", "ip": "192.0.2.21", "sn": "SN-1"}
    kept_path = {"name": "WR1 (Local API)", "ip": "192.0.2.31", "sn": "SN-1", "enabled": False}
    wr2 = {"name": "WR2", "ip": "192.0.2.22", "sn": "SN-2"}
    mqtt = {"name": "WR4", "type": "zendure_mqtt", "serial_number": "SN-4", "mqtt": {"broker_ref": "builtin"}}
    wr3 = {"name": "WR3", "ip": "192.0.2.23", "sn": "SN-3", "enabled": False}

    devices = _answered([wr1, kept_path, wr2, mqtt, wr3])

    assert [item["name"] for item in devices] == ["WR1", "WR1 (Local API)", "WR2", "WR4", "WR3"]
    assert devices[1] == kept_path
    assert devices[3] == mqtt
    assert devices[4] == wr3
    assert (devices[0]["ip"], devices[2]["ip"]) == ("192.0.2.21", "192.0.2.22")


def test_config_init_adds_no_local_api_inverter_to_an_installation_read_over_mqtt():
    mqtt = {"name": "WR1", "type": "zendure_mqtt", "serial_number": "SN-1", "mqtt": {"broker_ref": "builtin"}}

    assert _answered([mqtt]) == [mqtt]


def test_a_new_inverter_takes_a_name_no_kept_entry_holds(monkeypatch):
    kept = {"name": "WR2", "ip": "192.0.2.22", "sn": "SN-2", "enabled": False}
    answers = iter(["1", "", "192.0.2.21", "SN-1", "", "", "", "", ""])
    monkeypatch.setattr(config_init, "_read_line", lambda prompt: next(answers))

    devices = config_init.ask_devices([], {}, kept=[kept])

    assert [item["name"] for item in devices] == ["WR1"]
    answers = iter(["2", "", "192.0.2.21", "SN-1", "", "", "", "", "", "", "192.0.2.23", "SN-3", "", "", "", "", ""])
    devices = config_init.ask_devices([], {}, kept=[kept])
    assert [item["name"] for item in devices] == ["WR1", "WR3"]


def test_the_summary_says_which_entries_config_init_kept_as_they_are(capsys):
    config = {
        "devices": [
            {"name": "WR1", "ip": "192.0.2.21", "sn": "SN-1"},
            {"name": "WR1 (Local API)", "ip": "192.0.2.31", "sn": "SN-1", "enabled": False},
            {"name": "WR4", "type": "zendure_mqtt", "serial_number": "SN-4", "mqtt": {"broker_ref": "builtin"}},
        ]
    }

    config_init.print_summary(config, "config.json")

    lines = capsys.readouterr().out.splitlines()
    assert next(line for line in lines if line.strip().startswith("WR1:")).endswith("kWh")
    assert next(line for line in lines if "WR1 (Local API):" in line).endswith(", switched off")
    assert next(line for line in lines if "WR4:" in line).endswith(", over MQTT")


def test_config_init_asks_the_time_zone_and_where_the_live_files_go(monkeypatch, capsys):
    config = {"system": {"max_total_power": 800}, "winter": {}, "battery_full_charge_assist": {}}
    prompts = answers(monkeypatch, "", "", "Mars/Olympus", "Europe/Berlin", "/run/ems-solarflow", "")

    config_init.apply_system_basics(config, operation_in_runtime=True)

    assert config["system"]["timezone"] == "Europe/Berlin"
    assert config["storage"]["live_dir"] == "/run/ems-solarflow"
    assert sum("Time zone" in prompt for prompt in prompts) == 2
    assert "outside data/" in capsys.readouterr().out


def test_a_dash_or_an_empty_answer_leaves_the_time_zone_to_the_host_and_the_live_files_in_data(monkeypatch):
    config = {"system": {"max_total_power": 800, "timezone": "Asia/Bangkok"}, "storage": {"live_dir": "/run/x"}, "winter": {}, "battery_full_charge_assist": {}}
    answers(monkeypatch, "", "", "-", "-", "")

    config_init.apply_system_basics(config, operation_in_runtime=True)

    assert "timezone" not in config["system"]
    assert "live_dir" not in config.get("storage", {})

    fresh = {"system": {}, "winter": {}, "battery_full_charge_assist": {}}
    answers(monkeypatch, *([""] * 9))
    config_init.apply_system_basics(fresh, operation_in_runtime=True)
    assert "timezone" not in fresh["system"] and "storage" not in fresh

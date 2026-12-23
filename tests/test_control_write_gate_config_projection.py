# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Write-gate projection from a saved config, without loading it into EMS.

The Admin Console must be able to state which transports a stored config would
permit without becoming a second write-gate authority. These contracts pin the
projection to the same policy the running controller applies.
"""
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import ems.config as cfg

pytestmark = [
    pytest.mark.power_control,
    pytest.mark.unit,
]

GATES = ("api", "mqtt_local", "mqtt_zendure")


def _config(system=None, devices=None, zendure_mqtt=None):
    config = {"system": dict(system or {})}
    if devices is not None:
        config["devices"] = devices
    if zendure_mqtt is not None:
        config["zendure_mqtt"] = zendure_mqtt
    return config


def _system(**overrides):
    system = {
        "enabled": True,
        "dry_run": False,
        "simulation_mode": False,
        "allow_hardware_writes": True,
        "allow_mqtt_local_control_writes": True,
        "allow_mqtt_zendure_control_writes": True,
    }
    system.update(overrides)
    return system


def _globals_matching(system):
    return patch.multiple(
        cfg,
        DRY_RUN=system["dry_run"],
        SIMULATION_MODE=system["simulation_mode"],
        ARGS=SimpleNamespace(replay=False),
        ALLOW_HARDWARE_WRITES=system["allow_hardware_writes"],
        ALLOW_MQTT_LOCAL_CONTROL_WRITES=system["allow_mqtt_local_control_writes"],
        ALLOW_MQTT_ZENDURE_CONTROL_WRITES=system["allow_mqtt_zendure_control_writes"],
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"dry_run": True},
        {"simulation_mode": True},
        {"allow_hardware_writes": False},
        {"allow_mqtt_local_control_writes": False},
        {"allow_mqtt_zendure_control_writes": False},
        {"dry_run": True, "allow_hardware_writes": False},
        {
            "allow_hardware_writes": False,
            "allow_mqtt_local_control_writes": False,
            "allow_mqtt_zendure_control_writes": False,
        },
    ],
)
def test_projection_matches_the_loaded_resolver(overrides):
    """The projection is a view of one policy, never a second implementation."""

    system = _system(**overrides)
    config = _config(system)
    with _globals_matching(system):
        for gate in GATES:
            assert cfg.resolve_config_write_gate(config, gate) == cfg.resolve_write_gate(
                gate
            )


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"allow_state_reconciliation_writes": False},
        {"dry_run": True},
        {"simulation_mode": True},
        {"allow_hardware_writes": False},
        {"allow_mqtt_local_control_writes": False},
        {"allow_mqtt_zendure_control_writes": False},
        {"allow_hardware_writes": False, "allow_state_reconciliation_writes": False},
    ],
)
def test_state_projection_matches_the_loaded_state_resolver(overrides):
    """A state write a stored config allows is the one the running EMS allows."""

    system = _system(**{"allow_state_reconciliation_writes": True, **overrides})
    config = _config(system)
    with (
        _globals_matching(system),
        patch.object(
            cfg,
            "ALLOW_STATE_RECONCILIATION_WRITES",
            system["allow_state_reconciliation_writes"],
        ),
    ):
        for gate in GATES:
            assert cfg.resolve_config_state_write_gate(
                config, gate
            ) == cfg.resolve_state_write_gate(gate)


def test_missing_gate_keys_resolve_to_release_defaults():
    config = _config({"enabled": True, "dry_run": False, "simulation_mode": False})
    for gate in GATES:
        decision = cfg.resolve_config_write_gate(config, gate)
        assert decision.gate_enabled is True
        assert decision.allowed is True


def test_dry_run_blocks_every_transport():
    config = _config(_system(dry_run=True))
    for gate in GATES:
        decision = cfg.resolve_config_write_gate(config, gate)
        assert decision.allowed is False
        assert "dry_run" in decision.blocked_by


def test_simulation_mode_blocks_every_transport():
    config = _config(_system(simulation_mode=True))
    for gate in GATES:
        decision = cfg.resolve_config_write_gate(config, gate)
        assert decision.allowed is False
        assert "simulation_mode" in decision.blocked_by


def test_each_transport_names_its_own_gate():
    config = _config(
        _system(
            allow_hardware_writes=True,
            allow_mqtt_local_control_writes=False,
            allow_mqtt_zendure_control_writes=False,
        )
    )
    assert cfg.resolve_config_write_gate(config, "api").gate_name == (
        "allow_hardware_writes"
    )
    assert cfg.resolve_config_write_gate(config, "api").allowed is True
    assert cfg.resolve_config_write_gate(config, "mqtt_local").gate_name == (
        "allow_mqtt_local_control_writes"
    )
    assert cfg.resolve_config_write_gate(config, "mqtt_local").allowed is False
    assert cfg.resolve_config_write_gate(config, "mqtt_zendure").gate_name == (
        "allow_mqtt_zendure_control_writes"
    )
    assert cfg.resolve_config_write_gate(config, "mqtt_zendure").allowed is False


def test_unknown_transport_is_blocked_rather_than_borrowing_the_api_gate():
    config = _config(_system())
    decision = cfg.resolve_config_write_gate(config, "nonsense")
    assert decision.allowed is False
    assert decision.blocked_by == ("unknown_control_gate",)


@pytest.mark.parametrize("config", [None, [], "config", {"system": "broken"}])
def test_unreadable_config_fails_closed(config):
    for gate in GATES:
        decision = cfg.resolve_config_write_gate(config, gate)
        assert decision.allowed is False
        assert decision.gate_enabled is False
        assert decision.gate_name in decision.blocked_by


def test_non_boolean_gate_value_is_never_trusted_as_armed():
    config = _config(_system(allow_hardware_writes="true"))
    decision = cfg.resolve_config_write_gate(config, "api")
    assert decision.gate_enabled is False
    assert decision.allowed is False


def _api_device(name="api-1", enabled=True):
    return {
        "name": name,
        "ip": "192.168.50.20",
        "sn": "API-SERIAL",
        "enabled": enabled,
    }


def _mqtt_device(name, broker_ref, enabled=True, control=True):
    return {
        "name": name,
        "type": "zendure_mqtt",
        "enabled": enabled,
        "capabilities": {"write_output_limit": control},
        "mqtt": {"broker_ref": broker_ref, "device_id": name.upper()},
    }


def _brokers(**profiles):
    return {"brokers": {ref: dict(profile) for ref, profile in profiles.items()}}


def test_control_gate_counts_group_devices_by_their_transport():
    config = _config(
        _system(),
        devices=[
            _api_device("api-1"),
            _api_device("api-2"),
            _mqtt_device("local-1", "home"),
            _mqtt_device("cloud-1", "account"),
            {"type": "marstek_venus", "name": "marstek-1", "ip": "192.168.50.30", "capabilities": {"write_output_limit": True}},
            {"type": "marstek_venus", "name": "marstek-read", "ip": "192.168.50.31"},
            {"type": "anker_solix", "name": "anker-1", "ip": "192.168.50.32", "capabilities": {"write_output_limit": True}},
            {"type": "anker_solix", "name": "anker-read", "ip": "192.168.50.33"},
        ],
        zendure_mqtt=_brokers(
            home={"host": "192.168.50.10", "source": "local_mqtt"},
            account={"host": "mq.zen-iot.com", "source": "zendure_cloud_mqtt"},
        ),
    )
    assert cfg.config_control_gate_counts(config) == {
        "api": 2,
        "mqtt_local": 1,
        "mqtt_zendure": 1,
        "marstek_local": 1,
        "anker_local": 1,
    }


def test_disabled_and_telemetry_only_devices_arm_no_gate():
    config = _config(
        _system(),
        devices=[
            _api_device("api-off", enabled=False),
            _mqtt_device("mqtt-off", "home", enabled=False),
            _mqtt_device("telemetry", "home", control=False),
        ],
        zendure_mqtt=_brokers(home={"host": "192.168.50.10", "source": "local_mqtt"}),
    )
    assert cfg.config_control_gate_counts(config) == {
        "api": 0,
        "mqtt_local": 0,
        "mqtt_zendure": 0,
        "marstek_local": 0,
        "anker_local": 0,
    }


def test_broker_profile_decides_the_gate_not_the_device_entry():
    """The runtime takes the transport from the broker profile; so does this."""

    device = _mqtt_device("claims-local", "account")
    device["mqtt"]["source"] = "local_mqtt"
    config = _config(
        _system(),
        devices=[device],
        zendure_mqtt=_brokers(
            account={"host": "mq.zen-iot.com", "source": "zendure_cloud_mqtt"}
        ),
    )
    assert cfg.config_control_gate_counts(config)["mqtt_zendure"] == 1
    assert cfg.config_control_gate_counts(config)["mqtt_local"] == 0


def test_legacy_default_broker_without_source_counts_as_local():
    config = _config(
        _system(),
        devices=[_mqtt_device("legacy", "default")],
        zendure_mqtt={"host": "192.168.50.10"},
    )
    assert cfg.config_control_gate_counts(config)["mqtt_local"] == 1


def test_unresolvable_broker_ref_never_counts_as_an_api_device():
    config = _config(
        _system(),
        devices=[_mqtt_device("orphan", "missing")],
        zendure_mqtt=_brokers(home={"host": "192.168.50.10", "source": "local_mqtt"}),
    )
    counts = cfg.config_control_gate_counts(config)
    assert counts["api"] == 0
    assert counts["mqtt_local"] == 1


@pytest.mark.parametrize("config", [None, [], "config", {}, {"devices": "broken"}])
def test_gate_counts_stay_zero_for_an_unreadable_config(config):
    assert cfg.config_control_gate_counts(config) == {
        "api": 0,
        "mqtt_local": 0,
        "mqtt_zendure": 0,
        "marstek_local": 0,
        "anker_local": 0,
    }


def test_control_flags_read_a_normal_config():
    flags = cfg.config_control_flags(
        _config(_system(allow_state_reconciliation_writes=True))
    )
    assert flags == {
        "enabled": True,
        "dry_run": False,
        "simulation_mode": False,
        "allow_state_reconciliation_writes": True,
    }


def test_missing_control_flags_resolve_to_what_the_loader_applies():
    """A config without ``dry_run`` runs dry; the projection must say so."""

    flags = cfg.config_control_flags({"system": {}})
    loaded = cfg.apply_runtime_config_defaults({"system": {}})["system"]
    assert flags == {name: loaded[name] for name in flags}
    assert flags["dry_run"] is True
    assert flags["allow_state_reconciliation_writes"] is False


@pytest.mark.parametrize("name", sorted(cfg.CONTROL_FLAG_BLOCKING_SIDE))
@pytest.mark.parametrize("value", ["false", "true", "no", 0, 1, None])
def test_runtime_control_flag_never_trusts_a_non_boolean(name, value):
    blocking = cfg.CONTROL_FLAG_BLOCKING_SIDE[name]
    assert cfg.runtime_control_flag({name: value}, name) is blocking


@pytest.mark.parametrize("name", sorted(cfg.CONTROL_FLAG_BLOCKING_SIDE))
def test_runtime_control_flag_reads_real_booleans_and_defaults(name):
    assert cfg.runtime_control_flag({name: True}, name) is True
    assert cfg.runtime_control_flag({name: False}, name) is False
    assert cfg.runtime_control_flag({}, name) is cfg.control_flag_default(name)


def test_quoted_false_gate_closes_the_loaded_runtime(tmp_path):
    from types import SimpleNamespace

    config = cfg.default_runtime_config()
    config["system"].update(
        {
            "dry_run": False,
            "allow_hardware_writes": "false",
            "allow_state_reconciliation_writes": "false",
        }
    )
    config["config_upgrade"] = {"on_startup": "disabled"}
    path = tmp_path / "config.json"
    path.write_text(__import__("json").dumps(config))
    args = SimpleNamespace(
        config=str(path),
        dry_run=False,
        simulate=False,
        replay=None,
        self_test=False,
    )
    snapshot = {name: getattr(cfg, name) for name in dir(cfg) if name.isupper()}
    try:
        cfg.initialize(args, str(tmp_path))
        assert cfg.ALLOW_HARDWARE_WRITES is False
        assert cfg.ALLOW_STATE_RECONCILIATION_WRITES is False
        assert cfg.resolve_write_gate("api").allowed is False
    finally:
        for name, value in snapshot.items():
            setattr(cfg, name, value)


@pytest.mark.parametrize(
    "flag, blocking",
    [
        ("enabled", False),
        ("dry_run", True),
        ("simulation_mode", False),
        ("allow_state_reconciliation_writes", False),
    ],
)
def test_a_non_boolean_control_flag_resolves_to_its_blocking_side(flag, blocking):
    flags = cfg.config_control_flags(_config(_system(**{flag: "yes"})))
    assert flags[flag] is blocking


@pytest.mark.parametrize("config", [None, [], "config", {"system": "broken"}])
def test_control_flags_stay_safe_for_an_unreadable_config(config):
    flags = cfg.config_control_flags(config)
    assert flags["dry_run"] is False
    assert flags["simulation_mode"] is False


def test_a_config_without_a_system_block_runs_dry_as_ems_loads_it():
    """Not unreadable: the loader merges its defaults, and they run dry."""

    flags = cfg.config_control_flags({})
    assert flags["dry_run"] is True
    assert cfg.resolve_config_write_gate({}, "api").allowed is False


def test_grouped_control_devices_back_the_counts():
    config = _config(
        _system(),
        devices=[_api_device("api-1"), _mqtt_device("local-1", "home")],
        zendure_mqtt=_brokers(home={"host": "192.168.50.10", "source": "local_mqtt"}),
    )
    grouped = cfg.config_control_devices_by_gate(config)
    assert [item["name"] for item in grouped["api"]] == ["api-1"]
    assert [item["name"] for item in grouped["mqtt_local"]] == ["local-1"]
    assert grouped["mqtt_zendure"] == []
    assert cfg.config_control_gate_counts(config) == {
        gate: len(items) for gate, items in grouped.items()
    }


@pytest.mark.parametrize("gate", sorted(cfg.RELEASE_WRITE_GATE_DEFAULTS))
def test_an_explicit_null_gate_is_blocked_in_the_projection_too(gate):
    config = _config(_system(**{gate: None}))
    transport = {
        "allow_hardware_writes": "api",
        "allow_mqtt_local_control_writes": "mqtt_local",
        "allow_mqtt_zendure_control_writes": "mqtt_zendure",
        "allow_marstek_control_writes": "marstek_local",
        "allow_anker_control_writes": "anker_local",
    }[gate]
    assert cfg.resolve_config_write_gate(config, transport).allowed is False


@pytest.mark.parametrize("value", [None, "true", "yes"])
def test_an_invalid_simulation_mode_keeps_the_loop_running_dry(tmp_path, value):
    """The built-in simulation exits; a typo must not stop control altogether."""

    from types import SimpleNamespace

    config = cfg.default_runtime_config()
    config["system"].update({"dry_run": False, "simulation_mode": value})
    config["config_upgrade"] = {"on_startup": "disabled"}
    path = tmp_path / "config.json"
    path.write_text(__import__("json").dumps(config))
    args = SimpleNamespace(
        config=str(path), dry_run=False, simulate=False, replay=None,
        self_test=False,
    )
    snapshot = {name: getattr(cfg, name) for name in dir(cfg) if name.isupper()}
    try:
        cfg.initialize(args, str(tmp_path))
        assert cfg.SIMULATION_MODE is False
        assert cfg.DRY_RUN is True
        assert cfg.resolve_write_gate("api").allowed is False
    finally:
        for name, val in snapshot.items():
            setattr(cfg, name, val)

    flags = cfg.config_control_flags(config)
    assert flags["simulation_mode"] is False
    assert flags["dry_run"] is True
    assert cfg.resolve_config_write_gate(config, "api").blocked_by == ("dry_run",)

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read-only config/runtime overlap provenance for Admin maintenance (Tier 1)."""

import json
from types import SimpleNamespace

import pytest

from admin.config_runtime_overlap import (
    compute_overlap_provenance,
    read_runtime_state,
    resolve_runtime_state_path,
)
from ems.config import section_at

pytestmark = [
    pytest.mark.admin,
    pytest.mark.authority,
    pytest.mark.config,
    pytest.mark.maintenance,
    pytest.mark.integration,
    pytest.mark.simulation,
]


def _config():
    return {
        "system": {
            "enabled": True,
            "max_total_power": 1600,
            "loop_interval": 3,
            "min_output_limit": 35,
        },
        "winter": {"enabled": False},
        "devices": [
            {"name": "WR1", "max_power": 800, "pv_priority_factor": 1.0, "enabled": True},
        ],
    }


def test_no_runtime_data_is_all_config():
    prov = compute_overlap_provenance(_config(), {})
    assert prov["system.loop_interval"] == {
        "config_value": 3,
        "effective_value": 3,
        "source": "config",
    }
    assert prov["devices"]["WR1"]["max_power"]["source"] == "config"
    assert prov["winter.enabled"]["source"] == "config"


def test_the_place_search_s_settings_are_operating_values_that_apply_at_once():
    from admin.config_runtime_overlap import applies_live
    from ems.runtime_commands import OPERATION_SETTING_PATHS

    for path in ("forecast.nominatim_enabled", "forecast.nominatim_url"):
        assert path in OPERATION_SETTING_PATHS
        assert applies_live(path) is True
    assert applies_live("forecast.apikey") is False


def test_runtime_override_is_detected():
    runtime = {"system": {"loop_interval": 5}, "devices": {"WR1": {"max_power": 600}}}
    prov = compute_overlap_provenance(_config(), runtime)
    loop = prov["system.loop_interval"]
    assert loop["config_value"] == 3
    assert loop["effective_value"] == 5
    assert loop["source"] == "dashboard_override"
    device = prov["devices"]["WR1"]["max_power"]
    assert device["effective_value"] == 600
    assert device["source"] == "dashboard_override"


def test_runtime_equal_to_config_is_not_override():
    prov = compute_overlap_provenance(_config(), {"system": {"loop_interval": 3}})
    assert prov["system.loop_interval"]["source"] == "config"
    assert prov["system.loop_interval"]["effective_value"] == 3


def test_winter_enabled_override():
    prov = compute_overlap_provenance(_config(), {"winter": {"enabled": True}})
    assert prov["winter.enabled"]["effective_value"] is True
    assert prov["winter.enabled"]["source"] == "dashboard_override"


def test_missing_device_in_runtime_is_config():
    prov = compute_overlap_provenance(_config(), {"devices": {}})
    assert prov["devices"]["WR1"]["enabled"]["source"] == "config"


def test_a_device_is_compared_with_the_entry_its_serial_owns():
    """Two devices swapped names since the EMS started: each still shows its own live values."""

    config = _config()
    config["devices"] = [
        {"name": "WR2", "sn": "AAA", "max_power": 800, "pv_priority_factor": 1.0, "enabled": True},
        {"name": "WR1", "sn": "BBB", "max_power": 600, "pv_priority_factor": 1.0, "enabled": True},
    ]
    runtime = {"devices": {
        "WR1": {"identity": "AAA", "max_power": 400},
        "WR2": {"identity": "BBB", "max_power": 600},
    }}

    prov = compute_overlap_provenance(config, runtime)

    assert prov["devices"]["WR2"]["max_power"]["effective_value"] == 400
    assert prov["devices"]["WR2"]["max_power"]["source"] == "dashboard_override"
    assert prov["devices"]["WR1"]["max_power"]["source"] == "config"


def test_a_switched_off_duplicate_shows_no_live_value_of_the_running_device():
    config = _config()
    config["devices"] = [
        {"name": "WR1", "sn": "AAA", "max_power": 800, "pv_priority_factor": 1.0, "enabled": True},
        {"name": "WR1 spare", "sn": "AAA", "max_power": 1200, "pv_priority_factor": 1.0, "enabled": False},
    ]

    prov = compute_overlap_provenance(config, {"devices": {"WR1": {"identity": "AAA", "max_power": 400}}})

    assert prov["devices"]["WR1"]["max_power"]["effective_value"] == 400
    assert prov["devices"]["WR1 spare"]["max_power"]["source"] == "config"


def test_a_device_turned_telemetry_only_shows_no_override_for_being_out_of_control():
    """The mirror took it out of control; that is what the saved config asks for, not a Dashboard override."""

    config = _config()
    config["devices"] = [
        {"name": "WR1", "type": "zendure_mqtt", "serial_number": "AAA", "enabled": True, "mqtt": {"broker_ref": "default", "device_id": "dev-aaa"}},
    ]

    prov = compute_overlap_provenance(config, {"devices": {"WR1": {"identity": "AAA", "enabled": False}}})

    assert prov["devices"]["WR1"]["enabled"]["source"] == "config"
    assert prov["devices"]["WR1"]["enabled"]["config_value"] is False


def test_a_legacy_grid_off_mode_is_the_off_grid_mode_the_device_was_seeded_with():
    config = _config()
    config["devices"][0]["grid_off_mode"] = 1

    prov = compute_overlap_provenance(config, {"devices": {"WR1": {"offgrid_socket_mode": "eco"}}})

    assert (prov["devices"]["WR1"]["offgrid_socket_mode"]["config_value"], prov["devices"]["WR1"]["offgrid_socket_mode"]["source"]) == ("eco", "config")


def test_the_admin_seeds_a_device_as_the_ems_does(monkeypatch):
    """Paired with ems.runtime_state.build_runtime_defaults: the client's coercion, then the seed's."""

    from admin.config_runtime_overlap import _effective_values
    from ems import config as cfg
    from ems.clients import ZendureClient
    from ems.runtime_state import build_runtime_defaults

    monkeypatch.setattr(cfg, "MAX_DEVICE_POWER", 800)
    config = {"system": {"max_device_power": 800}}
    entries = [
        {"name": "A", "ip": "192.0.2.1", "sn": "S1"},
        {"name": "B", "ip": "192.0.2.2", "sn": "S2", "max_power": 0, "pv_priority_factor": 0, "ac_charge_enabled": False, "grid_off_mode": 1},
        {"name": "C", "ip": "192.0.2.3", "sn": "S3", "max_power": 599.5, "pv_priority_factor": 2.5, "grid_off_mode": 2},
        {"name": "D", "ip": "192.0.2.4", "sn": "S4", "max_power": "x", "pv_priority_factor": None, "ac_charge_enabled": None},
        {"name": "E", "ip": "192.0.2.5", "sn": "S5", "max_power": True, "pv_priority_factor": 0.001},
    ]
    for entry in entries:
        client = ZendureClient(
            entry["name"], entry["ip"], entry["sn"], None,
            entry.get("min_soc", 0), entry.get("max_soc", 0), entry.get("smart_mode", 1),
            entry.get("grid_off_mode"), entry.get("max_power", cfg.MAX_DEVICE_POWER),
            entry.get("pv_kwp", 1.0), entry.get("battery_kwh", 1.0), entry.get("pv_priority_factor", 1.0),
            ac_charge_enabled=entry.get("ac_charge_enabled", True),
        )
        seeded = build_runtime_defaults([client])["devices"][entry["name"]]

        assert _effective_values(entry, config) == {key: seeded[key] for key in _effective_values(entry, config)}, entry["name"]


def test_resolve_path_honors_configured_relative_path(tmp_path):
    context = SimpleNamespace(install_root=tmp_path)
    path = resolve_runtime_state_path(
        context, {"system": {"runtime_state_path": "data/rt.json"}}
    )
    assert path == str(tmp_path / "data" / "rt.json")


def test_resolve_path_defaults_when_config_silent(tmp_path):
    context = SimpleNamespace(install_root=tmp_path)
    path = resolve_runtime_state_path(context, {})
    assert path.endswith("runtime-state.json")


def test_resolve_path_absolute_is_used_verbatim(tmp_path):
    context = SimpleNamespace(install_root=tmp_path)
    absolute = str(tmp_path / "elsewhere" / "rt.json")
    path = resolve_runtime_state_path(context, {"system": {"runtime_state_path": absolute}})
    assert path == absolute


def test_read_missing_file_returns_empty(tmp_path):
    assert read_runtime_state(str(tmp_path / "nope.json")) == {}


def test_read_malformed_file_returns_empty(tmp_path):
    path = tmp_path / "rt.json"
    path.write_text("{not json", encoding="utf-8")
    assert read_runtime_state(str(path)) == {}


def test_read_valid_file(tmp_path):
    path = tmp_path / "rt.json"
    path.write_text(json.dumps({"system": {"loop_interval": 9}}), encoding="utf-8")
    assert read_runtime_state(str(path)) == {"system": {"loop_interval": 9}}


def _config_silent_on_every_overlap_key(**system):
    """An installation configured before these keys existed: none of them set."""

    return {
        "config_upgrade": {"on_startup": "disabled"},
        "system": {"dry_run": True, **system},
        "grid_meter": {"type": "shelly", "ip": "10.0.0.50"},
        "zendure_mqtt": {
            "brokers": {
                "local": {
                    "enabled": True,
                    "source": "local_mqtt",
                    "host": "10.0.0.60",
                    "port": 1883,
                }
            }
        },
        "devices": [
            {
                "type": "zendure_mqtt",
                "name": "WR1",
                "hardware_profile": "solarflow_800_pro_2",
                "mqtt": {
                    "broker_ref": "local",
                    "topic_family": "legacy_zendure_json",
                    "device_id": "DEV1",
                    "product_key": "PK1",
                },
                "capabilities": {"write_output_limit": True},
            }
        ],
    }


def _runtime_the_ems_seeds(tmp_path, config):
    """The runtime-state the EMS itself creates for ``config``, built the EMS's way."""

    from ems import config as cfg
    from ems.runtime_state import build_runtime_defaults
    from ems.zendure_mqtt.control_runtime import build_zendure_mqtt_control_runtime

    path = tmp_path / "config.json"
    path.write_text(json.dumps(config), encoding="utf-8")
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
        runtime = build_zendure_mqtt_control_runtime(
            cfg.CONFIG, service_factory=lambda _broker: SimpleNamespace()
        )
        assert not runtime.rejected, runtime.rejected
        return build_runtime_defaults(runtime.devices)
    finally:
        for name, value in snapshot.items():
            setattr(cfg, name, value)


@pytest.mark.parametrize("system", [{}, {"max_device_power": 1200}])
def test_every_overlap_key_defaults_to_what_the_ems_applies(tmp_path, system):
    """Walks every whitelisted key against the runtime the EMS seeds itself.

    The default stands in for the EMS when the config is silent. Written down a
    second time it drifts: AC charging was on in the EMS and off in this view, so
    every upgraded installation showed a Dashboard override nobody had made, and
    resetting it switched charging off.
    """

    from admin.config_runtime_overlap import (
        DEVICE_FIELDS,
        SECTION_FIELDS,
        SYSTEM_FIELDS,
    )

    config = _config_silent_on_every_overlap_key(**system)
    seeded = _runtime_the_ems_seeds(tmp_path, config)

    shown = compute_overlap_provenance(config, {})
    differing = []
    for key in SYSTEM_FIELDS:
        admin = shown["system." + key]["config_value"]
        if admin != seeded["system"].get(key):
            differing.append(("system." + key, admin, seeded["system"].get(key)))
    for section, fields in SECTION_FIELDS.items():
        for key in fields:
            admin = shown[section + "." + key]["config_value"]
            ems = (section_at(seeded, section) or {}).get(key)
            if admin != ems:
                differing.append((section + "." + key, admin, ems))
    for key in DEVICE_FIELDS:
        admin = shown["devices"]["WR1"][key]["config_value"]
        ems = seeded["devices"]["WR1"].get(key)
        if admin != ems:
            differing.append(("devices[]." + key, admin, ems))

    assert differing == [], differing

    provenance = compute_overlap_provenance(config, seeded)
    overrides = sorted(
        path
        for path, entry in provenance.items()
        if path != "devices" and entry["source"] != "config"
    ) + sorted(
        "devices.WR1." + key
        for key, entry in provenance["devices"]["WR1"].items()
        if entry["source"] != "config"
    )
    assert overrides == []


@pytest.mark.parametrize("key", ["grid_target_discharge_w", "grid_target_charge_w"])
def test_a_grid_target_shows_as_the_ems_reads_it(key):
    """A hand-entered 250 W is out of range, and the EMS aims for 0 W; the Admin must not show 250 as in effect."""

    config = _config()
    config["system"][key] = 250
    prov = compute_overlap_provenance(config, {"system": {key: -10}})
    stale = compute_overlap_provenance(_config(), {"system": {key: 250}})

    assert prov[f"system.{key}"]["config_value"] == 0
    assert prov[f"system.{key}"]["effective_value"] == -10
    assert stale[f"system.{key}"]["effective_value"] == 0


@pytest.mark.parametrize(("kind", "value", "shown"), [
    ("coordinate", 52.52, 52.52),
    ("coordinate", 13, 13.0),
    ("coordinate", "52.52", None),
    ("coordinate", True, None),
    ("coordinate", float("nan"), None),
    ("name_or_none", " Home Broker ", "Home Broker"),
    ("name_or_none", "", None),
    ("name_or_none", 7, None),
])
def test_the_place_and_the_broker_show_as_the_ems_reads_them(kind, value, shown):
    """A value the EMS cannot read (ems.config._readable) is not shown as the one it runs."""

    from admin.config_runtime_overlap import _coerce

    assert _coerce(value, kind) == shown


def test_a_place_written_as_text_reads_from_the_config_and_gives_way_in_the_runtime_state():
    """As the EMS: the config's ``"52.5"`` is read (normalize_forecast_config), a runtime ``"52.5"`` falls back to it."""

    shown = compute_overlap_provenance({"forecast": {"latitude": "52.5"}}, {"forecast": {"latitude": "48.1", "longitude": 13.4}})

    assert shown["forecast.latitude"]["config_value"] == 52.5
    assert shown["forecast.latitude"]["effective_value"] == 52.5
    assert shown["forecast.longitude"]["effective_value"] == 13.4


def test_the_place_s_name_shows_as_the_runtime_state_holds_it():
    shown = compute_overlap_provenance({"forecast": {}}, {"forecast": {"latitude": 52.52, "longitude": 13.4, "place_name": "Berlin, Land Berlin, DE"}})

    assert shown["forecast.place_name"]["effective_value"] == "Berlin, Land Berlin, DE"


def test_a_forecast_value_held_in_a_form_the_ems_does_not_read_gives_way_to_the_config():
    """As ems.config.forecast_over: ``"yes"`` is no switch and ``"90"`` no number of days there."""

    shown = compute_overlap_provenance(
        {"forecast": {"enabled": False, "history_days": 365}},
        {"forecast": {"enabled": "yes", "history_days": "90", "publish": {"interval_seconds": 120}}},
    )

    assert shown["forecast.enabled"]["effective_value"] is False
    assert shown["forecast.history_days"]["effective_value"] == 365
    assert shown["forecast.publish.interval_seconds"]["effective_value"] == 120


def test_a_forecast_value_held_out_of_its_bounds_shows_as_the_ems_bounds_it():
    """Written by hand: a latitude off the globe reads as no place, too few days of history as the least."""

    shown = compute_overlap_provenance({}, {"forecast": {"latitude": 200, "longitude": 13.4, "history_days": 10}})

    assert shown["forecast.latitude"]["effective_value"] is None
    assert shown["forecast.history_days"]["effective_value"] == 30
    assert shown["forecast.longitude"]["effective_value"] == 13.4

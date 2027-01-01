# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Every device entry and the grid meter can name a web page the dashboard opens.

A device's ``link`` belongs to its inverter, its battery or both
(``link_scope``); ``battery_link`` gives the battery a page of its own. The EMS
reads them for the dashboard (``ems.config.device_links``), the Admin console
carries them through every kind of device it edits, and only an ``http`` or
``https`` page with a host and no user name or password ever becomes a link.
"""

import json
from pathlib import Path

import pytest

from admin.maintenance_config import load_maintenance_config, prepare_maintenance_config_apply
from ems import config as cfg
from ems.config_catalog import DEVICE_LINK_FIELD_KEYS, config_field_index

pytestmark = [
    pytest.mark.contract,
    pytest.mark.config,
    pytest.mark.admin,
    pytest.mark.maintenance,
]

ROOT = Path(__file__).resolve().parents[1]

_ZENDURE = {"name": "WR1", "ip": "192.168.1.100", "sn": "AAA", "max_power": 800}
_KINDS = {
    "marstek": {"name": "Venus", "type": "marstek_venus", "ip": "192.168.1.80"},
    "anker": {"name": "Solarbank", "type": "anker_solix", "ip": "192.168.1.81"},
    "e3dc": {"name": "E3DC", "type": "e3dc_modbus", "ip": "192.168.1.40"},
    "opendtu": {"name": "Balcony", "type": "opendtu_http", "ip": "192.168.1.70", "serial": "116491234567"},
    "sunspec": {"name": "Roof", "type": "sunspec_modbus", "ip": "192.168.1.90"},
    "huawei": {"name": "Huawei", "type": "huawei_sun2000_modbus", "ip": "192.168.1.91"},
    "zendure_mqtt": {
        "type": "zendure_mqtt",
        "name": "MQTT WR",
        "serial_number": "MQTT1",
        "mqtt": {"topic_family": "zensdk_ha_scalar", "device_id": "MQTT1"},
        "capabilities": {"read_power": True, "read_soc": True, "write_output_limit": False},
    },
}
_LINKS = {"link": "http://192.168.1.80/", "link_scope": "inverter", "battery_link": "https://bms.local:8443/"}


@pytest.fixture(autouse=True)
def _isolate(isolated_install_root):
    return isolated_install_root


def _write(base_dir, devices, grid_meter=None):
    config_dir = base_dir / "config"
    config_dir.mkdir(exist_ok=True)
    (config_dir / "config.json").write_text(
        json.dumps(
            {
                "system": {"max_total_power": 800},
                "devices": devices,
                "grid_meter": grid_meter or {"type": "shelly", "ip": "192.168.1.3"},
            }
        ),
        encoding="utf-8",
    )


def _apply(tmp_path, change):
    loaded = load_maintenance_config(base_dir=str(tmp_path))
    draft = loaded["draft"]
    change(draft)
    return prepare_maintenance_config_apply(draft, loaded["revision"], base_dir=str(tmp_path))


def test_each_device_s_page_stands_where_its_scope_says():
    devices = [
        {"name": " WR1 ", "link": " http://192.168.1.100/ "},
        {"name": "Inverter only", "link": "http://192.168.1.101/", "link_scope": "inverter"},
        {"name": "Battery only", "link": "http://192.168.1.102/", "link_scope": "battery"},
        {"name": "Own battery page", "link": "http://192.168.1.103/", "link_scope": "inverter", "battery_link": "http://bms.local/"},
        {"name": "Battery page alone", "battery_link": "https://bms.local/"},
        {"name": "Unknown scope", "link": "http://192.168.1.104/", "link_scope": "roof"},
        {"name": "No link"},
        {"name": "WR1", "link": "http://192.168.1.250/"},
        {"link": "http://192.168.1.251/"},
        "not an entry",
    ]

    links = cfg.device_links(devices, {"type": "shelly", "link": "http://192.168.1.3/"})

    assert links == {
        "devices": {
            "WR1": {"inverter": "http://192.168.1.100/", "battery": "http://192.168.1.100/"},
            "Inverter only": {"inverter": "http://192.168.1.101/", "battery": ""},
            "Battery only": {"inverter": "", "battery": "http://192.168.1.102/"},
            "Own battery page": {"inverter": "http://192.168.1.103/", "battery": "http://bms.local/"},
            "Battery page alone": {"inverter": "", "battery": "https://bms.local/"},
            "Unknown scope": {"inverter": "http://192.168.1.104/", "battery": "http://192.168.1.104/"},
        },
        "grid": "http://192.168.1.3/",
    }
    assert cfg.device_links(None) == {"devices": {}, "grid": ""}
    lone = json.loads('{"link": "http://192.168.1.5/\\ud83d"}')["link"]
    assert cfg.device_links([{"name": "WR1", "link": lone}], {"link": lone}) == {"devices": {"WR1": {"inverter": lone, "battery": lone}}, "grid": lone}


@pytest.mark.parametrize(
    "address",
    ["javascript:alert(1)", "ftp://192.168.1.5/", "http://admin:secret@192.168.1.5/", "http://user@192.168.1.5/", "http://", "http://my host/", 5],
)
def test_nothing_but_a_web_page_becomes_a_link(address):
    links = cfg.device_links([{"name": "WR1", "link": address, "battery_link": address}], {"link": address})

    assert links == {"devices": {}, "grid": ""}
    assert cfg.dashboard_flow_links({"solar": address})["solar"] == ""


def test_the_catalogue_declares_the_link_fields_as_the_ems_reads_them():
    index = config_field_index(scope="maintenance", allow_secret=False)

    assert [index[f"devices[].{key}"]["type"] for key in DEVICE_LINK_FIELD_KEYS] == ["web_address", "select", "web_address"]
    assert tuple(index["devices[].link_scope"]["options"]) == cfg.DEVICE_LINK_SCOPES
    assert index["grid_meter.link"]["type"] == "web_address"


def test_the_ems_hands_its_dashboard_the_links_of_the_config_it_runs():
    entry = (ROOT / "ems-solarflow-api-control.py").read_text(encoding="utf-8")

    assert 'device_links=cfg.device_links(\n                    cfg.CONFIG.get("devices"),\n                    cfg.CONFIG.get("grid_meter")\n                ),' in entry


@pytest.mark.parametrize("kind", ["zendure", *_KINDS])
def test_the_admin_shows_and_keeps_each_kind_s_links(tmp_path, kind):
    entry = dict(_ZENDURE) if kind == "zendure" else dict(_KINDS[kind])
    devices = [{**entry, **_LINKS}] if kind == "zendure" else [dict(_ZENDURE), {**entry, **_LINKS}]
    _write(tmp_path, devices)

    loaded = load_maintenance_config(base_dir=str(tmp_path))
    assert {key: loaded["draft"]["devices"][-1].get(key) for key in DEVICE_LINK_FIELD_KEYS} == _LINKS

    prepared = _apply(
        tmp_path,
        lambda draft: draft["devices"][-1].update({"link": " https://192.168.1.99/ui ", "link_scope": "both", "battery_link": ""}),
    )

    assert prepared["status"] == "ok", prepared
    written = json.loads(prepared["payload"])["devices"][-1]
    assert written["link"] == "https://192.168.1.99/ui"
    assert written["link_scope"] == "both"
    assert "battery_link" not in written


@pytest.mark.parametrize("kind", ["zendure", "zendure_mqtt", "marstek", "opendtu"])
@pytest.mark.parametrize(
    "key, value",
    [("link", "http://admin:secret@192.168.1.5/"), ("battery_link", "javascript:alert(1)"), ("link_scope", "roof")],
)
def test_the_admin_refuses_a_link_the_ems_would_not_open(tmp_path, kind, key, value):
    entry = dict(_ZENDURE) if kind == "zendure" else dict(_KINDS[kind])
    devices = [entry] if kind == "zendure" else [dict(_ZENDURE), entry]
    _write(tmp_path, devices)

    prepared = _apply(tmp_path, lambda draft: draft["devices"][-1].update({key: value}))

    assert prepared["status"] != "ok"
    assert "config_value_invalid" in json.dumps(prepared)


def test_the_admin_keeps_the_grid_meter_s_page_across_a_change_of_type(tmp_path):
    _write(tmp_path, [dict(_ZENDURE)], {"type": "shelly", "ip": "192.168.1.3", "link": "http://192.168.1.3/"})

    loaded = load_maintenance_config(base_dir=str(tmp_path))
    assert loaded["draft"]["grid_meter"]["link"] == "http://192.168.1.3/"

    prepared = _apply(tmp_path, lambda draft: draft["grid_meter"].update({"type": "shelly_3em_gen1", "ip": "192.168.1.4"}))
    assert prepared["status"] == "ok", prepared
    assert json.loads(prepared["payload"])["grid_meter"]["link"] == "http://192.168.1.3/"

    refused = _apply(tmp_path, lambda draft: draft["grid_meter"].update({"link": "http://user:pw@192.168.1.3/"}))
    assert refused["status"] != "ok"
    assert "config_value_invalid" in json.dumps(refused)


_IDENTITY_KEY = b"external-mqtt-identity-key-32byt"


@pytest.mark.parametrize("family", ["ems_solarflow", "ems_consumer"])
def test_the_admin_gives_an_external_device_and_a_consumer_a_web_page(tmp_path, family):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    external = {"name": "Garage", "type": "external_mqtt", "mqtt": {"broker_ref": "house", "topic_family": family, "device_id": "EXAMPLE0000001"}, "link": "http://192.168.1.120/"}
    (config_dir / "config.json").write_text(
        json.dumps(
            {
                "devices": [dict(_ZENDURE), external],
                "zendure_mqtt": {"brokers": {"house": {"enabled": True, "source": "local_mqtt", "host": "10.0.0.5"}}},
                "grid_meter": {"type": "shelly", "ip": "192.168.1.3"},
            }
        ),
        encoding="utf-8",
    )

    loaded = load_maintenance_config(base_dir=str(tmp_path), identity_token_key=_IDENTITY_KEY)
    assert loaded["draft"]["devices"][1]["link"] == "http://192.168.1.120/"

    def apply(change):
        draft = load_maintenance_config(base_dir=str(tmp_path), identity_token_key=_IDENTITY_KEY)
        change(draft["draft"]["devices"][1])
        return prepare_maintenance_config_apply(draft["draft"], draft["revision"], base_dir=str(tmp_path), identity_token_key=_IDENTITY_KEY)

    prepared = apply(lambda item: item.update({"link": "https://garage.local/", "link_scope": "inverter"}))
    assert prepared["status"] == "ok", prepared
    written = json.loads(prepared["payload"])["devices"][1]
    assert written == {**external, "link": "https://garage.local/", "link_scope": "inverter"}

    refused = apply(lambda item: item.update({"link": "http://user:pw@garage.local/"}))
    assert refused["status"] != "ok"
    assert "config_value_invalid" in json.dumps(refused)

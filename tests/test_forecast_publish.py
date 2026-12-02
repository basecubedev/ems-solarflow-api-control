# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The forecast on MQTT: which topics, what they carry, when they are sent, and where to.

A fake paho client records what would be sent; nothing reaches a broker. The
target is one of the EMS's broker profiles, never a Zendure cloud broker,
and its secret comes from the credential store.
"""

import json

import pytest

from ems import config as config_mod
from ems.forecast import publish

pytestmark = pytest.mark.unit

ISSUED = 1781506800


def _snapshot(level=3, full_at=1781517600, surplus=650.0):
    return {
        "schema_version": 1,
        "issued_at": ISSUED,
        "zone": "Europe/Berlin",
        "now": {"surplus_w": surplus, "level": level},
        "attribution": "Weather data by Open-Meteo.com, CC BY 4.0, processed by the EMS",
        "days": [
            {
                "date": "2026-06-15",
                "coarse": False,
                "pv_kwh": {"p10": 7.0, "p50": 8.25, "p90": 9.1},
                "load_kwh": {"p10": 6.0, "p50": 7.5, "p90": 9.0},
                "battery_full_at": {"p10": full_at - 1800, "p50": full_at, "p90": full_at + 1800} if full_at else None,
                "battery_full_probability": 0.92,
                "soc_max": {"p10": 99.0, "p50": 100.0, "p90": 100.0},
                "import_kwh": {"p10": 0.5, "p50": 1.0, "p90": 2.0},
                "surplus_kwh": {"p10": 1.0, "p50": 2.5, "p90": 3.5},
                "self_sufficiency_percent": 87,
                "level": level,
                "quality_percent": 96,
                "sky": "clear",
                "surplus_window": {"start": 1781514000, "end": 1781532000},
                "export_window": None,
            },
            {"date": "2026-06-16", "pv_kwh": {"p10": 1.0, "p50": 2.0, "p90": 3.0}, "level": 0, "sky": "overcast"},
        ],
        "devices": {"Garage East": [{"pv_kwh": 4.1, "battery_full_probability": 0.9, "battery_full_at": {"p50": full_at}}, {"pv_kwh": 1.0}]},
    }


def test_each_value_is_a_topic_of_its_own_in_plain_units():
    sent = publish.messages(_snapshot())

    assert sent["ems-forecast/issued_at"] == "2026-06-15T09:00:00+02:00"
    assert sent["ems-forecast/today/pv_kwh"] == "8.25"
    assert sent["ems-forecast/today/battery_full_at"] == "2026-06-15T12:00:00+02:00"
    assert sent["ems-forecast/today/battery_full_probability"] == "0.92"
    assert sent["ems-forecast/today/level"] == "3"
    assert sent["ems-forecast/today/surplus_window_start"] == "2026-06-15T11:00:00+02:00"
    assert sent["ems-forecast/today/export_window_start"] is None
    assert sent["ems-forecast/tomorrow/level"] == "0"
    assert sent["ems-forecast/tomorrow/battery_full_at"] is None
    assert sent["ems-forecast/now/surplus_w"] == "650"
    assert sent["ems-forecast/device/garage_east/today/pv_kwh"] == "4.1"
    summary = json.loads(sent["ems-forecast/summary"])
    assert [day["date"] for day in summary["days"]] == ["2026-06-15", "2026-06-16"]
    assert summary["attribution"].startswith("Weather data by Open-Meteo.com")


def test_every_topic_sent_is_one_the_contract_names():
    named = {topic for topic, _text in publish.TOPICS}
    for topic in publish.messages(_snapshot()):
        relative = topic.removeprefix("ems-forecast/")
        parts = relative.split("/")
        if parts[0] in publish.DAY_NAMES:
            relative = "/".join(["<day>", *parts[1:]])
        if parts[0] == "device":
            relative = "/".join(["device", "<device>", "<day>", *parts[3:]])
        assert relative in named, topic


class FakeClient:
    instances = []

    def __init__(self, v5):
        self.v5 = v5
        self.published = []
        self.will = None
        self.credentials = None
        self.connected_to = None
        self.stopped = False
        FakeClient.instances.append(self)

    def username_pw_set(self, username, password=None):
        self.credentials = (username, password)

    def tls_set(self, **kwargs):
        self.tls = kwargs

    def tls_insecure_set(self, value):
        self.insecure = value

    def will_set(self, topic, payload, qos=0, retain=False):
        self.will = (topic, payload, retain)

    def connect_async(self, host, port, keepalive=60):
        self.connected_to = (host, port)

    def loop_start(self):
        return None

    def loop_stop(self):
        self.stopped = True

    def disconnect(self):
        return None

    def publish(self, topic, payload, qos=0, retain=False, properties=None):
        self.published.append((topic, payload, retain, properties))


def _publisher(interval=300, spawned=None):
    FakeClient.instances = []
    connection = {"host": "broker.local", "port": 1883, "tls": False, "tls_insecure": False, "username": "ems", "password": "pw"}
    return publish.ForecastPublisher(
        "ems-mqtt",
        connection,
        interval,
        client_factory=FakeClient,
        expiry_factory=lambda seconds: ("expiry", seconds),
        spawn=(spawned.append if spawned is not None else None),
    )


def test_the_first_publish_only_connects_with_its_last_will_and_its_account():
    publisher = _publisher()

    publisher.publish(_snapshot(), 1000)

    client = FakeClient.instances[0]
    assert client.connected_to == ("broker.local", 1883)
    assert client.will == ("ems-forecast/status", "offline", True)
    assert client.credentials == ("ems", "pw")
    assert client.published == []


def test_once_connected_everything_is_sent_retained_with_an_expiry_then_only_what_changed():
    publisher = _publisher(interval=300)
    publisher.publish(_snapshot(), 1000)
    client = FakeClient.instances[0]
    publisher._on_connect(client, None, None, 0)

    publisher.publish(_snapshot(), 1000)
    first = {topic: (payload, retain, properties) for topic, payload, retain, properties in client.published}
    assert first["ems-forecast/status"] == ("online", True, None)
    assert first["ems-forecast/today/level"] == ("3", True, ("expiry", 660))
    assert first["ems-forecast/today/export_window_start"][0] == ""

    client.published.clear()
    publisher.publish(_snapshot(level=2), 1100)
    assert [topic for topic, *_rest in client.published] == ["ems-forecast/now/level", "ems-forecast/today/level", "ems-forecast/summary"]

    client.published.clear()
    publisher.publish(_snapshot(level=2), 1300)
    assert len(client.published) > 40


def test_a_broker_that_cannot_be_reached_says_so_until_it_answers():
    publisher = _publisher()
    publisher.publish(_snapshot(), 1000)
    client = FakeClient.instances[0]

    assert client.on_connect_fail == publisher._on_connect_fail
    publisher._on_connect_fail(client, None)
    assert publisher.status()["error"] == "unreachable"
    publisher._on_connect(client, None, None, 0)
    assert publisher.status()["error"] is None


def test_a_broker_refusing_mqtt5_is_spoken_to_in_3_1_1_without_expiry():
    """The reconnect runs off the network thread; the test runs it itself, after the refusal."""

    spawned = []
    publisher = _publisher(spawned=spawned)
    publisher.publish(_snapshot(), 1000)
    first = FakeClient.instances[0]
    assert first.v5 is True

    publisher._on_connect(first, None, None, 132)
    assert len(spawned) == 1 and len(FakeClient.instances) == 1

    spawned[0]()
    second = FakeClient.instances[-1]
    assert second.v5 is False
    assert first.stopped
    publisher._on_connect(second, None, None, 0)
    publisher.publish(_snapshot(), 1000)
    assert all(properties is None for *_rest, properties in second.published)


def test_closing_says_offline():
    publisher = _publisher()
    publisher.publish(_snapshot(), 1000)
    client = FakeClient.instances[0]
    publisher._on_connect(client, None, None, 0)

    publisher.close()

    assert client.published[-1] == ("ems-forecast/status", "offline", True, None)
    assert client.stopped


def _config(source="local_mqtt", host="broker.local"):
    return {"zendure_mqtt": {"brokers": {"ems-mqtt": {"host": host, "port": 1883, "source": source, "username": "u", "password": "p"}}}}


def test_the_target_is_a_broker_profile_of_the_ems():
    connection = publish.resolve_target(_config(), "ems-mqtt")

    assert (connection["host"], connection["port"], connection["username"], connection["password"]) == ("broker.local", 1883, "u", "p")


@pytest.mark.parametrize(
    ("config", "name", "reason"),
    [
        (_config(), None, "forecast_publish_broker_missing"),
        (_config(), "elsewhere", "forecast_publish_broker_unknown"),
        (_config(source="zendure_cloud_mqtt"), "ems-mqtt", "forecast_publish_broker_is_cloud"),
    ],
)
def test_a_target_that_cannot_be_used_is_refused_with_its_reason(config, name, reason):
    with pytest.raises(publish.PublishSetupError) as caught:
        publish.resolve_target(config, name)

    assert caught.value.reason == reason


class _Accounts:
    def resolve(self, ref):
        from ems.mqtt_credentials import MqttCredentials

        return MqttCredentials("ems", "secret", None, None)


def test_the_targets_offered_are_exactly_the_profiles_the_publisher_takes():
    config = {
        "devices": [{"type": "zendure_mqtt", "enabled": True, "sn": "SN1", "mqtt": {"broker_ref": "read"}}],
        "zendure_mqtt": {
            "host": "legacy.local",
            "port": 1883,
            "brokers": {
                "ems-mqtt": {"host": "broker.local", "port": 1883, "source": "local_mqtt", "username": "u", "password": "p"},
                "cloud": {"host": "mqtt.zen-iot.com", "port": 1883, "source": "zendure_cloud_mqtt", "username": "u", "password": "p"},
                "unplaced": {"host": "", "port": 1883, "source": "local_mqtt"},
                "garage": {"host": "garage.local", "port": 8883, "tls": True, "source": "local_mqtt", "username": "g", "password": "p"},
                "off": {"enabled": False, "host": "off.local", "port": 1883, "source": "local_mqtt"},
                "read": {"host": "read.local", "port": 1883, "source": "local_mqtt", "credentials_ref": "read"},
                "unread": {"host": "unread.local", "port": 1883, "source": "local_mqtt", "credentials_ref": "unread"},
                "bridge": {"host": "192.168.1.110", "port": 1884, "source": "local_mqtt", "credentials_ref": "ems-mqtt"},
                "crossed": {"host": "crossed.local", "port": 1883, "tls": False, "tls_insecure": True, "source": "local_mqtt"},
                "badport": {"host": "badport.local", "port": 70000, "source": "local_mqtt"},
            },
        },
    }
    targets = [target["ref"] for target in config_mod.forecast_publish_targets(config)]

    assert config_mod.forecast_publish_targets(config)[2] == {"ref": "garage", "host": "garage.local", "port": 8883}
    assert targets == ["default", "ems-mqtt", "garage", "read", "bridge"]
    names = ("default", "ems-mqtt", "cloud", "unplaced", "garage", "off", "read", "unread", "bridge", "crossed", "badport", "elsewhere", None)
    for name in names:
        try:
            publish.resolve_target(config, name, resolver=_Accounts())
            taken = True
        except publish.PublishSetupError:
            taken = False
        assert taken is (name in targets), name
    refusals = {name: config_mod.forecast_publish_refusal(config, name) for name in names}
    assert {refusals["off"], refusals["unread"]} == {"forecast_publish_broker_off", "forecast_publish_broker_unused"}
    assert refusals["crossed"] == refusals["badport"] == "forecast_publish_broker_invalid"
    assert {reason for reason in refusals.values() if reason} == set(config_mod.FORECAST_PUBLISH_REFUSALS)


def test_publishing_switched_on_without_a_usable_broker_says_why_in_the_status():
    publisher = publish.build_publisher({"publish": {"enabled": True, "broker": "elsewhere", "interval_seconds": 300}}, _config())

    assert publisher.status() == {"broker": "elsewhere", "connected": False, "last_publish_at": None, "error": "forecast_publish_broker_unknown"}
    assert publish.build_publisher({"publish": {"enabled": False}}, _config()) is None


def test_a_device_name_becomes_one_topic_level():
    assert publish.device_topic_id("Garage East #2") == "garage_east_2"
    assert publish.device_topic_id("///") == "device"


def test_on_the_built_in_broker_the_ems_account_may_write_the_forecast_and_no_account_claims_its_tree():
    from admin.mqtt_broker import EMS_ACCOUNT, render_acl, topic_prefix_problem, parse_settings

    settings, issues = parse_settings({"schema_version": 1, "enabled": True, "port": 1883, "anonymous": False, "accounts": [{"name": "home", "credentials_ref": "mqtt-broker-home"}]})
    assert not issues
    acl = render_acl(settings).splitlines()
    ems = acl[acl.index(f"user {EMS_ACCOUNT}") :]

    assert "topic write ems-forecast/#" in ems[: ems.index("")]
    assert topic_prefix_problem("ems-forecast") == "This prefix belongs to a protected tree."
    assert topic_prefix_problem("ems-forecast/today") == "This prefix belongs to a protected tree."


def test_the_user_guide_names_every_topic_with_its_meaning_and_no_other():
    """Two lists that must agree: the publisher's contract and the guide a home automation is built from."""

    from pathlib import Path
    import re

    guide = (Path(__file__).resolve().parents[1] / "docs" / "user" / "dashboard" / "forecast.md").read_text(encoding="utf-8")
    documented = {topic: text for topic, text in re.findall(r"^\| `ems-forecast/([^`]+)` \| (.+?) \|$", guide, re.MULTILINE)}

    assert documented == {topic: text for topic, text in publish.TOPICS}

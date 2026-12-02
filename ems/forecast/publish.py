# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The forecast's values on MQTT, for home automation to read: retained, expiring, under ``ems-forecast/``.

The target is one of the broker profiles the EMS already knows
(``zendure_mqtt.brokers``, the built-in broker among them), named by
``forecast.publish.broker``; its account and password stay in the credential
store. A Zendure cloud broker is never a target. Each value is a topic of its
own, a plain number or an ISO time, so a rule in ioBroker, Node-RED or FHEM
reads it without parsing; ``summary`` carries the week as JSON. A value is
sent when it changes and all of them every ``interval_seconds``; MQTT 5's
message expiry lets them lapse when the EMS stops sending, and the last will
sets ``status`` to ``offline``. A value the forecast does not have is sent
empty, which clears what the broker retained.

The topic list (``TOPICS``) is the contract the user documentation names.

Import-side-effect-free.
"""

import json
import logging
import re
import threading
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ems.logging_utils import log_event
from ems.zendure_mqtt.builtin_broker import FORECAST_TOPIC_ROOT as TOPIC_ROOT

STATUS_TOPIC = f"{TOPIC_ROOT}/status"
SUMMARY_TOPIC = f"{TOPIC_ROOT}/summary"
KEEPALIVE_SECONDS = 60
EXPIRY_MARGIN_SECONDS = 60
PROTOCOL_REFUSED = frozenset({1, 132})
UNREACHABLE = "unreachable"
CREDENTIALS_UNRESOLVED = "forecast_publish_credentials_unresolved"
PUBLISH_ERRORS = (CREDENTIALS_UNRESOLVED, UNREACHABLE)

DAY_VALUES = (
    ("pv_kwh", "PV energy of the day, P50, kWh"),
    ("pv_kwh_p10", "PV energy, cautious (P10), kWh"),
    ("pv_kwh_p90", "PV energy, good (P90), kWh"),
    ("load_kwh", "Household consumption of the day, P50, kWh"),
    ("battery_full_at", "When the batteries are full (P50), ISO time; empty when unlikely"),
    ("battery_full_probability", "Chance the batteries get full that day, 0 to 1"),
    ("soc_max", "Highest total charge of the day, P50, percent"),
    ("import_kwh", "Energy from the grid, P50, kWh"),
    ("surplus_kwh", "PV no battery takes (exported or curtailed), P50, kWh"),
    ("self_sufficiency", "Share of the consumption covered without the grid, percent"),
    ("level", "Day level: 0 poor, 1 fair, 2 good, 3 excellent"),
    ("quality", "PV of the day against a cloudless day, percent"),
    ("sky", "clear, mixed or overcast"),
    ("surplus_window_start", "Start of the first window with PV beyond the consumption, ISO time"),
    ("surplus_window_end", "End of that window, ISO time"),
    ("export_window_start", "Start of the time after a full battery, ISO time"),
    ("export_window_end", "End of that time, ISO time"),
)
DEVICE_VALUES = ("pv_kwh", "battery_full_at", "battery_full_probability")
DAY_NAMES = ("today", "tomorrow")
TOPICS = (
    ("status", "online or offline"),
    ("issued_at", "When the forecast was issued, ISO time"),
    ("summary", "The week as JSON"),
    ("now/surplus_w", "PV beyond the consumption now (forecast), W"),
    ("now/level", "Today's level"),
    *((f"<day>/{name}", text) for name, text in DAY_VALUES),
    *((f"device/<device>/<day>/{name}", "The same per device") for name in DEVICE_VALUES),
)


class PublishSetupError(ValueError):
    """The publishing target cannot be used; ``reason`` is safe to log."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def device_topic_id(name):
    """A device's name as one topic level: lower case, letters, digits, ``_`` and ``-``."""

    cleaned = re.sub(r"[^a-z0-9_-]+", "_", str(name).strip().lower()).strip("_")
    return cleaned or "device"


def _zone(snapshot):
    try:
        return ZoneInfo(snapshot.get("zone") or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc


def _iso(epoch, zone):
    if epoch is None:
        return None
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc).astimezone(zone).isoformat()


def _text(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float):
        return f"{value:.3f}".rstrip("0").rstrip(".") if abs(value) < 1e6 else str(value)
    return str(value)


def _mid(values):
    return (values or {}).get("p50")


def day_values(day, zone):
    """``{name: value}`` of one day of the snapshot, in the topics' units."""

    pv = day.get("pv_kwh") or {}
    full = day.get("battery_full_at") or {}
    surplus_window = day.get("surplus_window") or {}
    export_window = day.get("export_window") or {}
    return {
        "pv_kwh": pv.get("p50"),
        "pv_kwh_p10": pv.get("p10"),
        "pv_kwh_p90": pv.get("p90"),
        "load_kwh": _mid(day.get("load_kwh")),
        "battery_full_at": _iso(full.get("p50"), zone),
        "battery_full_probability": day.get("battery_full_probability"),
        "soc_max": _mid(day.get("soc_max")),
        "import_kwh": _mid(day.get("import_kwh")),
        "surplus_kwh": _mid(day.get("surplus_kwh")),
        "self_sufficiency": day.get("self_sufficiency_percent"),
        "level": day.get("level"),
        "quality": day.get("quality_percent"),
        "sky": day.get("sky"),
        "surplus_window_start": _iso(surplus_window.get("start"), zone),
        "surplus_window_end": _iso(surplus_window.get("end"), zone),
        "export_window_start": _iso(export_window.get("start"), zone),
        "export_window_end": _iso(export_window.get("end"), zone),
    }


def messages(snapshot):
    """``{topic: payload or None}`` for a snapshot; ``None`` is sent empty."""

    zone = _zone(snapshot)
    result = {f"{TOPIC_ROOT}/issued_at": _iso(snapshot.get("issued_at"), zone)}
    now = snapshot.get("now") or {}
    result[f"{TOPIC_ROOT}/now/surplus_w"] = _text(now.get("surplus_w"))
    result[f"{TOPIC_ROOT}/now/level"] = _text(now.get("level"))
    days = snapshot.get("days") or []
    for index, name in enumerate(DAY_NAMES):
        values = day_values(days[index], zone) if index < len(days) else {}
        for key, _description in DAY_VALUES:
            result[f"{TOPIC_ROOT}/{name}/{key}"] = _text(values.get(key))
    for device, device_days in sorted((snapshot.get("devices") or {}).items()):
        topic_id = device_topic_id(device)
        for index, name in enumerate(DAY_NAMES):
            day = device_days[index] if index < len(device_days or []) and device_days[index] else {}
            full = (day.get("battery_full_at") or {}).get("p50")
            result[f"{TOPIC_ROOT}/device/{topic_id}/{name}/pv_kwh"] = _text(day.get("pv_kwh"))
            result[f"{TOPIC_ROOT}/device/{topic_id}/{name}/battery_full_at"] = _iso(full, zone)
            result[f"{TOPIC_ROOT}/device/{topic_id}/{name}/battery_full_probability"] = _text(day.get("battery_full_probability"))
    summary = {
        "schema_version": snapshot.get("schema_version"),
        "issued_at": _iso(snapshot.get("issued_at"), zone),
        "days": [{"date": day.get("date"), "coarse": day.get("coarse"), **day_values(day, zone)} for day in days],
        "attribution": snapshot.get("attribution"),
    }
    result[SUMMARY_TOPIC] = json.dumps(summary, separators=(",", ":"), sort_keys=True)
    return result


def resolve_target(config, broker_name, resolver=None):
    """The connection of the broker profile ``broker_name``, credentials resolved; raises ``PublishSetupError``."""

    from ems.config import _zendure_mqtt_broker_connection, forecast_publish_refusal
    from ems.mqtt_credentials import MqttCredentialError, resolve_mqtt_profile_credentials

    refusal = forecast_publish_refusal(config, broker_name)
    if refusal is not None:
        raise PublishSetupError(refusal)
    connection = _zendure_mqtt_broker_connection(config, broker_name)
    try:
        resolved = resolve_mqtt_profile_credentials(connection, resolver=resolver)
    except MqttCredentialError:
        raise PublishSetupError(CREDENTIALS_UNRESOLVED) from None
    return resolved


def _paho_client(protocol_v5):
    import paho.mqtt.client as mqtt

    protocol = mqtt.MQTTv5 if protocol_v5 else mqtt.MQTTv311
    return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="ems-forecast", protocol=protocol)


def _expiry_properties(seconds):
    from paho.mqtt.packettypes import PacketTypes
    from paho.mqtt.properties import Properties

    properties = Properties(PacketTypes.PUBLISH)
    properties.MessageExpiryInterval = int(seconds)
    return properties


class ForecastPublisher:
    """One connection to one broker; ``publish`` never blocks on the network."""

    def __init__(self, broker_name, connection, interval_seconds, *, client_factory=None, expiry_factory=None, spawn=None):
        self.broker_name = broker_name
        self.connection = connection
        self.interval = int(interval_seconds)
        self._client_factory = client_factory or _paho_client
        self._expiry_factory = expiry_factory or _expiry_properties
        self._spawn = spawn or (lambda target: threading.Thread(target=target, name="forecast-mqtt-reconnect", daemon=True).start())
        self._client = None
        self._v5 = True
        self._connected = threading.Event()
        self._sent = {}
        self._next_full = 0
        self.last_publish_at = None
        self.error = None

    def _connect(self):
        client = self._client_factory(self._v5)
        if self.connection.get("username"):
            client.username_pw_set(self.connection["username"], self.connection.get("password") or None)
        from ems.config import configure_mqtt_client_tls

        configure_mqtt_client_tls(client, tls=bool(self.connection.get("tls")), tls_insecure=bool(self.connection.get("tls_insecure")))
        client.will_set(STATUS_TOPIC, "offline", qos=1, retain=True)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_connect_fail = self._on_connect_fail
        client.connect_async(self.connection["host"], int(self.connection.get("port") or 1883), keepalive=KEEPALIVE_SECONDS)
        client.loop_start()
        self._client = client

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        code = getattr(reason_code, "value", reason_code)
        if code == 0:
            self._connected.set()
            self._sent.clear()
            self._next_full = 0
            self.error = None
            log_event(logging.INFO, "forecast_publish_connected", broker=self.broker_name, mqtt5=self._v5)
            return
        self.error = f"refused_{code}"
        if self._v5 and code in PROTOCOL_REFUSED:
            self._v5 = False
            self._spawn(self._reconnect)

    def _on_connect_fail(self, client, userdata):
        if self.error != UNREACHABLE:
            log_event(logging.WARNING, "forecast_publish_failed", broker=self.broker_name, reason=UNREACHABLE)
        self.error = UNREACHABLE

    def _reconnect(self):
        self.close(say_offline=False)
        self._connect()

    def _on_disconnect(self, client, userdata, flags, reason_code=None, properties=None):
        self._connected.clear()

    def publish(self, snapshot, now, changed=False):
        if self._client is None:
            try:
                self._connect()
            except (OSError, ValueError) as exc:
                self.error = type(exc).__name__
                log_event(logging.WARNING, "forecast_publish_failed", broker=self.broker_name, reason=self.error)
                self._client = None
            return
        if not self._connected.is_set():
            return
        full = now >= self._next_full
        expiry = self._expiry_factory(2 * self.interval + EXPIRY_MARGIN_SECONDS) if self._v5 else None
        outgoing = {STATUS_TOPIC: "online", **messages(snapshot)}
        for topic, payload in outgoing.items():
            if not full and self._sent.get(topic, object()) == payload:
                continue
            arguments = {"qos": 0, "retain": True}
            if expiry is not None and topic != STATUS_TOPIC:
                arguments["properties"] = expiry
            self._client.publish(topic, payload or "", **arguments)
            self._sent[topic] = payload
        if full:
            self._next_full = now + self.interval
        self.last_publish_at = now

    def status(self):
        return {
            "broker": self.broker_name,
            "connected": self._connected.is_set(),
            "last_publish_at": self.last_publish_at,
            "error": self.error,
        }

    def close(self, say_offline=True):
        client = self._client
        if client is None:
            return
        try:
            if say_offline and self._connected.is_set():
                client.publish(STATUS_TOPIC, "offline", qos=1, retain=True)
            client.disconnect()
            client.loop_stop()
        except (OSError, ValueError):
            pass
        self._client = None
        self._connected.clear()


class UnavailablePublisher:
    """Stands in for a publisher whose target cannot be used, so the status says why."""

    def __init__(self, broker_name, reason):
        self.broker_name = broker_name
        self.reason = reason

    def publish(self, snapshot, now, changed=False):
        return None

    def status(self):
        return {"broker": self.broker_name, "connected": False, "last_publish_at": None, "error": self.reason}

    def close(self, say_offline=True):
        return None


def build_publisher(settings, config):
    """The publisher the settings ask for: ``None`` when publishing is off, ``UnavailablePublisher`` when it cannot start."""

    publish = settings.get("publish") or {}
    if not publish.get("enabled"):
        return None
    try:
        connection = resolve_target(config, publish.get("broker"))
    except PublishSetupError as exc:
        log_event(logging.WARNING, "forecast_publish_unavailable", reason=exc.reason)
        return UnavailablePublisher(publish.get("broker"), exc.reason)
    return ForecastPublisher(publish.get("broker"), connection, publish.get("interval_seconds") or 300)

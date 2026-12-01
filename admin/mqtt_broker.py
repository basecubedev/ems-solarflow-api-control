# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The built-in MQTT broker: its settings, its files and its two containers.

The Admin owns the broker. ``config/mqtt/broker.json`` holds the switch, the
port, the anonymous switch and the accounts; their passwords live encrypted in
the credential store. Everything Mosquitto and the mapping container read is
rendered from those into ``<install>/mqtt/`` and started as the compose project
``ems-mqtt``, beside the EMS and independent of it.

What the regulation reads is protected in every mode: the mapping's outputs
under ``ems-solarflow/`` and ``ems-consumer/``, the Zendure trees and the topic of an MQTT grid meter
on this broker. Anonymous clients and accounts without the matching option can
neither read nor write there; Mosquitto checks ``deny`` before any grant. The
EMS's own account may write the forecast under ``ems-forecast/``, which no
account can claim as its prefix; the EMS never reads it back.
"""

import base64
import contextlib
import hashlib
import json
import os
import re
import secrets
import socket
import threading
import time
from dataclasses import dataclass, field, replace

from admin.deployment import DockerCompose, DockerError
from ems.config import default_mqtt_port, grid_meter_mqtt_settings, rewrite_retired_config_shapes
from ems.file_io import atomic_write_bytes
from ems.zendure_mqtt.builtin_broker import (
    BUILTIN_CREDENTIALS_REF,
    BUILTIN_PROFILE_REF,
    EMS_COMMAND_TOPICS,
    FORECAST_TOPIC_ROOT,
    MAPPING_STATUS_PARTS,
    NATIVE_TOPIC_ROOTS,
    NATIVE_TOPIC_TREES,
    broker_settings_path,
    builtin_broker_refs,
    builtin_profile_users,
    forecast_publishes_here,
    mapping_status_path,
    mappings_path,
)
from ems.zendure_mqtt.external_catalog import EXTERNAL_TOPIC_FAMILIES
from ems.zendure_mqtt.config_entries import config_entry_enabled
from mqtt_mapping.config import load_mappings_file, mappings_file_signature, read_mappings_document, saved_brokers

SETTINGS_SCHEMA_VERSION = 1
MOSQUITTO_IMAGE = "eclipse-mosquitto:2.1.2-alpine"
COMPOSE_PROJECT = "ems-mqtt"
BROKER_SERVICE = "ems-mqtt-broker"
MAPPING_SERVICE = "ems-mqtt-mapping"
WORKSPACE_DIRNAME = "mqtt"
BROKER_FILES_DIRNAME = "broker"
MAPPING_FILES_DIRNAME = "mapping"
CONTAINER_PORT = 1883
DEFAULT_PORT = 1883
DEFAULT_ACCOUNT = "devices"
INTERNAL_ACCOUNTS = ("ems", "ems-mapping", "ems-admin")
EMS_ACCOUNT, MAPPING_ACCOUNT, ADMIN_ACCOUNT = INTERNAL_ACCOUNTS
OUTPUT_TREES = tuple(f"{entry.prefix}/#" for entry in EXTERNAL_TOPIC_FAMILIES.values())
ZENDURE_TREES = NATIVE_TOPIC_TREES
ZENDURE_DEVICE_GRANTS = (
    "topic read iot/#",
    "topic write iot/+/+/properties/report",
    "topic write iot/+/+/+/+/+/#",
    "topic read Zendure/#",
    "topic write Zendure/+/+/+",
    "topic readwrite /#",
)
THIS_HOST_NAMES = ("127.0.0.1", "localhost", "::1", "host.docker.internal")
RESERVED_PREFIX_ROOTS = (
    *(entry.prefix for entry in EXTERNAL_TOPIC_FAMILIES.values()),
    *(root for root in NATIVE_TOPIC_ROOTS if root),
    FORECAST_TOPIC_ROOT,
)
PASSWORD_ITERATIONS = 101
PASSWORD_SALT_BYTES = 12
START_TIMEOUT_SECONDS = 20.0
CONFIG_FOLLOW_SECONDS = 2.0
BROKER_MEMORY_LIMIT_BYTES = 32 * 1024 * 1024
SECRET_FILE_MODE = 0o600
PRIVATE_DIR_MODE = 0o700
SOCKET_TABLES = ("/proc/net/tcp", "/proc/net/tcp6")
TCP_LISTEN = "0A"

ISSUE_CODES = (
    "mqtt_broker_settings_invalid",
    "mqtt_broker_port_invalid",
    "mqtt_broker_port_in_use",
    "mqtt_broker_no_access",
    "mqtt_broker_account_name_invalid",
    "mqtt_broker_account_duplicate",
    "mqtt_broker_account_reserved",
    "mqtt_broker_account_unknown",
    "mqtt_broker_account_password_missing",
    "mqtt_broker_account_password_invalid",
    "mqtt_broker_topic_prefix_invalid",
    "mqtt_broker_grid_meter_topic_unprotectable",
    "mqtt_broker_grid_meter_account_shared",
    "mqtt_broker_grid_meter_account_lacks_option",
    "mqtt_broker_shared_account_zendure",
    "mqtt_broker_runs_as_root",
    "mqtt_broker_grid_meter_reader_denied",
    "mqtt_broker_profile_name_reserved",
)

_ACCOUNT_NAME = re.compile(r"[A-Za-z0-9_-]{1,32}")
_PREFIX = re.compile(r"[A-Za-z0-9_.:-]{1,64}(?:/[A-Za-z0-9_.:-]{1,64}){0,7}")
_ACL_TOPIC = re.compile(r"[^\s+#\x00-\x1f\x7f]+")
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128


@dataclass(frozen=True)
class Account:
    name: str
    topic_prefix: str | None = None
    bridge: bool = False
    zendure: bool = False

    @property
    def credentials_ref(self) -> str:
        return credentials_ref_for(self.name)


@dataclass(frozen=True)
class BrokerSettings:
    enabled: bool = False
    port: int = DEFAULT_PORT
    anonymous: bool = False
    accounts: tuple[Account, ...] = ()
    grid_meter_account: str | None = None

    def account(self, name) -> Account | None:
        return next((item for item in self.accounts if item.name == name), None)


def credentials_ref_for(name) -> str:
    return f"mqtt-broker-{str(name).lower()}"


def _issue(code, message, path=""):
    return {"code": code, "path": path, "message": message}


def default_settings() -> BrokerSettings:
    return BrokerSettings(accounts=(Account(DEFAULT_ACCOUNT),))


def settings_document(settings: BrokerSettings) -> dict:
    return {
        "schema_version": SETTINGS_SCHEMA_VERSION,
        "enabled": settings.enabled,
        "port": settings.port,
        "anonymous": settings.anonymous,
        "accounts": [
            {
                "name": account.name,
                "credentials_ref": account.credentials_ref,
                "topic_prefix": account.topic_prefix,
                "bridge": account.bridge,
                "zendure": account.zendure,
            }
            for account in settings.accounts
        ],
        "grid_meter_account": settings.grid_meter_account,
    }


def valid_account_name(name) -> bool:
    return isinstance(name, str) and _ACCOUNT_NAME.fullmatch(name) is not None


def topic_prefix_problem(prefix) -> str | None:
    if prefix is None:
        return None
    if not isinstance(prefix, str) or _PREFIX.fullmatch(prefix) is None:
        return "A prefix is one to eight topic levels of up to 64 letters, digits and _ . : -."
    if prefix.split("/", 1)[0] in RESERVED_PREFIX_ROOTS:
        return "This prefix belongs to a protected tree."
    return None


def parse_settings(document):
    """``(BrokerSettings, [])`` for a valid document, or ``(None, issues)``."""

    if not isinstance(document, dict) or document.get("schema_version") != SETTINGS_SCHEMA_VERSION:
        return None, [_issue("mqtt_broker_settings_invalid", "broker.json has an unknown form.")]
    issues = []
    enabled = document.get("enabled", False)
    anonymous = document.get("anonymous", False)
    if not isinstance(enabled, bool) or not isinstance(anonymous, bool):
        issues.append(_issue("mqtt_broker_settings_invalid", "enabled and anonymous are true or false."))
    port = document.get("port", DEFAULT_PORT)
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        issues.append(_issue("mqtt_broker_port_invalid", "The port is a number from 1 to 65535.", "port"))
    raw_accounts = document.get("accounts", [])
    if not isinstance(raw_accounts, list):
        raw_accounts = []
        issues.append(_issue("mqtt_broker_settings_invalid", "accounts must be a list.", "accounts"))
    accounts = []
    seen = set()
    for index, raw in enumerate(raw_accounts):
        path = f"accounts[{index}]"
        if not isinstance(raw, dict):
            issues.append(_issue("mqtt_broker_settings_invalid", "An account is a JSON object.", path))
            continue
        account, problems = _parse_account(raw, path, seen)
        issues.extend(problems)
        if account is not None:
            seen.add(account.name.lower())
            accounts.append(account)
    grid_meter_account = document.get("grid_meter_account")
    if grid_meter_account is not None and grid_meter_account not in {item.name for item in accounts}:
        issues.append(
            _issue("mqtt_broker_account_unknown", "The grid meter account does not exist.", "grid_meter_account")
        )
    if not issues and not anonymous and not accounts:
        issues.append(_issue("mqtt_broker_no_access", "Without anonymous access the broker needs an account."))
    if issues:
        return None, issues
    return BrokerSettings(enabled, port, anonymous, tuple(accounts), grid_meter_account), []


def _parse_account(raw, path, seen):
    name = raw.get("name")
    if not valid_account_name(name):
        return None, [_issue("mqtt_broker_account_name_invalid", "A name is 1 to 32 of A-Z a-z 0-9 _ -.", f"{path}.name")]
    if name.lower() in INTERNAL_ACCOUNTS:
        return None, [_issue("mqtt_broker_account_reserved", f"{name} is used by the system.", f"{path}.name")]
    if name.lower() in seen:
        return None, [_issue("mqtt_broker_account_duplicate", f"{name} exists twice.", f"{path}.name")]
    prefix = raw.get("topic_prefix")
    problem = topic_prefix_problem(prefix)
    if problem:
        return None, [_issue("mqtt_broker_topic_prefix_invalid", problem, f"{path}.topic_prefix")]
    bridge, zendure = raw.get("bridge", False), raw.get("zendure", False)
    if not isinstance(bridge, bool) or not isinstance(zendure, bool):
        return None, [_issue("mqtt_broker_settings_invalid", "bridge and zendure are true or false.", path)]
    return Account(name, prefix, bridge, zendure), []


def policy_issues(settings: BrokerSettings, grid_topic=None) -> list[dict]:
    """Rights broker.json asks for that the broker does not grant; :func:`granted` leaves them out.

    A change may not ask for one, but a file that already does still loads,
    renders without it and stops, so nothing is locked behind it.
    """

    issues = []
    shared = settings.account(DEFAULT_ACCOUNT)
    if shared is not None and shared.zendure:
        issues.append(
            _issue(
                "mqtt_broker_shared_account_zendure",
                f"{DEFAULT_ACCOUNT} is shared by every device, so its Zendure option is ignored; "
                "give Zendure devices an account of their own.",
                "accounts",
            )
        )
    if settings.grid_meter_account == DEFAULT_ACCOUNT:
        issues.append(
            _issue(
                "mqtt_broker_grid_meter_account_shared",
                f"Every device on {DEFAULT_ACCOUNT} could send grid readings, so it does not carry the grid meter; "
                "give the meter an account of its own.",
                "grid_meter_account",
            )
        )
    allowed = granted(settings)
    meter = allowed.account(allowed.grid_meter_account) if grid_topic else None
    missing = [option for option in options_for_topic(grid_topic) if not getattr(meter, option)] if meter else []
    if missing:
        issues.append(
            _issue(
                "mqtt_broker_grid_meter_account_lacks_option",
                f"The grid meter publishes on {grid_topic}; until its account {meter.name} has the option "
                f"{missing[0]}, the topic stays closed to it.",
                "grid_meter_account",
            )
        )
    return issues


def granted(settings: BrokerSettings) -> BrokerSettings:
    """``settings`` without the rights :func:`policy_issues` names for the shared account."""

    accounts = tuple(
        replace(account, zendure=False) if account.name == DEFAULT_ACCOUNT else account for account in settings.accounts
    )
    meter = None if settings.grid_meter_account == DEFAULT_ACCOUNT else settings.grid_meter_account
    return replace(settings, accounts=accounts, grid_meter_account=meter)


def password_problem(password) -> str | None:
    if not isinstance(password, str) or not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        return f"A password has {MIN_PASSWORD_LENGTH} to {MAX_PASSWORD_LENGTH} characters."
    if any(ord(char) < 32 or char == ":" for char in password):
        return "A password holds no control characters and no colon."
    return None


def generate_password() -> str:
    return secrets.token_urlsafe(18)


def hash_password(password, *, salt=None, iterations=PASSWORD_ITERATIONS) -> str:
    """Mosquitto's ``$7$`` form: PBKDF2-SHA512 with a random salt."""

    salt = secrets.token_bytes(PASSWORD_SALT_BYTES) if salt is None else salt
    digest = hashlib.pbkdf2_hmac("sha512", password.encode("utf-8"), salt, iterations)
    encode = base64.b64encode
    return f"$7${iterations}${encode(salt).decode()}${encode(digest).decode()}"


def this_broker_endpoints(port, host_addresses=()) -> set[tuple[str, int]]:
    """Every ``(host, port)`` that reaches the built-in broker.

    This host's names on the port it publishes, and the container's own name on
    the port it listens on inside Docker, which stays the same when the
    published one moves.
    """

    names = {*THIS_HOST_NAMES, *(str(address).strip().lower() for address in host_addresses)}
    return {*((name, port) for name in names), (BROKER_SERVICE, CONTAINER_PORT)}


def _reaches_this_broker(endpoint, port, host_addresses) -> bool:
    host = str(endpoint.get("host") or "").strip().lower()
    return (host, endpoint.get("port", DEFAULT_PORT)) in this_broker_endpoints(port, host_addresses)


def grid_meter_topic(config, *, port=DEFAULT_PORT, host_addresses=()) -> str | None:
    """The topic an MQTT grid meter reads on the built-in broker, or ``None``.

    A meter reaches the broker through the built-in profile, through another
    profile or its own inline settings naming this host and the broker's port.
    """

    if not isinstance(config, dict):
        return None
    config, _rewritten = rewrite_retired_config_shapes(config)
    settings = grid_meter_mqtt_settings(config.get("grid_meter"))
    ref = settings.get("broker_ref")
    if ref:
        section = config.get("zendure_mqtt") if isinstance(config.get("zendure_mqtt"), dict) else {}
        brokers = section.get("brokers") if isinstance(section.get("brokers"), dict) else {}
        profile = brokers.get(ref) if isinstance(brokers.get(ref), dict) else {}
        on_this_broker = ref in builtin_broker_refs(config) or _reaches_this_broker(
            profile, port, host_addresses
        )
    else:
        on_this_broker = _reaches_this_broker(settings, port, host_addresses)
    if not on_this_broker:
        return None
    topic = settings.get("topic")
    return topic.strip() if isinstance(topic, str) and topic.strip() else None


def grid_meter_reader(config, credential_store) -> str | None:
    """The account the EMS reads its MQTT grid meter with: ``ems`` on the built-in profile, else its own, ``None`` anonymous."""

    settings = grid_meter_mqtt_settings(config.get("grid_meter") if isinstance(config, dict) else None)
    ref = settings.get("broker_ref")
    source = settings
    if ref:
        if ref in builtin_broker_refs(config):
            return EMS_ACCOUNT
        section = config.get("zendure_mqtt") if isinstance(config.get("zendure_mqtt"), dict) else {}
        brokers = section.get("brokers") if isinstance(section.get("brokers"), dict) else {}
        source = brokers.get(ref) if isinstance(brokers.get(ref), dict) else {}
    credentials_ref = source.get("credentials_ref")
    if isinstance(credentials_ref, str) and credentials_ref:
        secret = credential_store.load_mqtt_broker_secret(credentials_ref)
        return secret.username if secret is not None and secret.username else None
    username = source.get("username")
    return username.strip() if isinstance(username, str) and username.strip() else None


def options_for_topic(topic) -> list[str]:
    """The account options a topic needs: ``bridge`` under a catalog tree, ``zendure`` under a Zendure tree."""

    def within(tree):
        root = tree[:-2]
        return topic.startswith(f"{root}/") or bool(root) and topic == root

    needed = ["bridge"] if any(within(tree) for tree in OUTPUT_TREES) else []
    if any(within(tree) for tree in ZENDURE_TREES):
        needed.append("zendure")
    return needed


def render_mosquitto_conf(settings: BrokerSettings) -> str:
    return "\n".join(
        [
            "per_listener_settings false",
            f"listener {CONTAINER_PORT}",
            f"allow_anonymous {'true' if settings.anonymous else 'false'}",
            "password_file /mosquitto/config/passwd",
            "acl_file /mosquitto/config/acl",
            "persistence true",
            "persistence_location /mosquitto/data/",
            "message_size_limit 65536",
            "max_connections 64",
            f"memory_limit {BROKER_MEMORY_LIMIT_BYTES}",
            "max_queued_messages 1000",
            "log_dest stdout",
            "",
        ]
    )


def _denials(account, grid_topic, grid_meter_account):
    denied = []
    if account is None or not account.bridge:
        denied.extend(OUTPUT_TREES)
    if account is None or not account.zendure:
        denied.extend(ZENDURE_TREES)
    if grid_topic and (account is None or account.name != grid_meter_account):
        denied.append(grid_topic)
    return [f"topic deny {topic}" for topic in denied]


def render_acl(settings: BrokerSettings, *, grid_topic=None) -> str:
    """The ACL: anonymous clients first, then every account, then the internal ones."""

    if grid_topic is not None and _ACL_TOPIC.fullmatch(grid_topic) is None:
        raise ValueError("mqtt_broker_grid_meter_topic_unprotectable")
    lines = []
    if settings.anonymous:
        lines += ["topic readwrite #", *_denials(None, grid_topic, settings.grid_meter_account), ""]
    for account in settings.accounts:
        lines.append(f"user {account.name}")
        if account.topic_prefix:
            lines.append(f"topic readwrite {account.topic_prefix}/#")
        elif not account.zendure:
            lines.append("topic readwrite #")
        if account.bridge:
            lines += [f"topic readwrite {tree}" for tree in OUTPUT_TREES]
        if account.zendure:
            lines += list(ZENDURE_DEVICE_GRANTS)
        if grid_topic and account.name == settings.grid_meter_account:
            lines.append(f"topic readwrite {grid_topic}")
        lines += _denials(account, grid_topic, settings.grid_meter_account)
        lines.append("")
    lines += [f"user {EMS_ACCOUNT}", *(f"topic read {tree}" for tree in OUTPUT_TREES)]
    lines += [f"topic read {tree}" for tree in ZENDURE_TREES]
    if grid_topic:
        lines.append(f"topic read {grid_topic}")
    lines += [*(f"topic write {topic}" for topic in EMS_COMMAND_TOPICS), f"topic write {FORECAST_TOPIC_ROOT}/#", ""]
    lines += [f"user {MAPPING_ACCOUNT}", "topic read #", *(f"topic write {tree}" for tree in OUTPUT_TREES), ""]
    lines += [f"user {ADMIN_ACCOUNT}", "topic read #", "topic read $SYS/#", ""]
    return "\n".join(lines)


def render_passwd(passwords) -> str:
    """``passwords`` maps a user name to its clear password; only hashes are written."""

    return "".join(f"{name}:{hash_password(password)}\n" for name, password in sorted(passwords.items()))


def broker_service_lines(compose_text) -> list[str] | None:
    """The broker's own lines in a rendered compose file; ``up`` recreates it when they change."""

    lines = compose_text.splitlines() if isinstance(compose_text, str) else []
    header = f"  {BROKER_SERVICE}:"
    if header not in lines:
        return None
    service = []
    for line in lines[lines.index(header) + 1:]:
        if not line.startswith("    "):
            break
        service.append(line)
    return service


MAPPING_STATUS_IN_CONTAINER = f"/app/status/{MAPPING_STATUS_PARTS[1]}"
_HARDENING = (
    "    read_only: true",
    "    cap_drop: [ALL]",
    '    security_opt: ["no-new-privileges:true"]',
    "    pids_limit: 64",
)


def render_compose(*, port, admin_image, puid, pgid) -> str:
    """The ``ems-mqtt`` project; paths are relative to ``<install>/mqtt/``.

    Directories are mounted, never single files: the Admin replaces a file
    atomically, and a file mount would keep showing the container the old one.
    """

    return "\n".join(
        [
            f"name: {COMPOSE_PROJECT}",
            "services:",
            f"  {BROKER_SERVICE}:",
            f"    image: {MOSQUITTO_IMAGE}",
            f"    container_name: {BROKER_SERVICE}",
            f'    user: "{puid}:{pgid}"',
            f'    ports: ["{port}:{CONTAINER_PORT}"]',
            "    volumes:",
            f"      - ./{BROKER_FILES_DIRNAME}:/mosquitto/config:ro",
            "      - ./data:/mosquitto/data",
            *_HARDENING,
            "    mem_limit: 96m",
            "    restart: unless-stopped",
            f"  {MAPPING_SERVICE}:",
            f"    image: {admin_image}",
            f"    container_name: {MAPPING_SERVICE}",
            f'    user: "{puid}:{pgid}"',
            '    entrypoint: ["python", "-B", "-m", "mqtt_mapping"]',
            "    command:",
            "      - --mappings",
            "      - /app/config/mqtt/mappings.json",
            "      - --brokers",
            "      - /app/mqtt/mapping/mapping-credentials.json",
            "      - --status",
            f"      - {MAPPING_STATUS_IN_CONTAINER}",
            "    environment:",
            '      TZ: "${TZ:-UTC}"',
            "    volumes:",
            "      - ../config/mqtt:/app/config/mqtt:ro",
            f"      - ./{MAPPING_FILES_DIRNAME}:/app/mqtt/mapping:ro",
            f"      - ../data/{MAPPING_STATUS_PARTS[0]}:/app/status",
            *_HARDENING,
            "    tmpfs:",
            "      - /tmp:size=8m,mode=1777",
            "    mem_limit: 128m",
            "    healthcheck:",
            '      test: ["CMD", "python", "-B", "-m", "mqtt_mapping", "--healthcheck",'
            f' "--status", "{MAPPING_STATUS_IN_CONTAINER}"]',
            "      interval: 30s",
            "      timeout: 10s",
            "      retries: 3",
            "    restart: unless-stopped",
            "",
        ]
    )


def local_profile_endpoints(config, credential_store):
    """Every enabled local MQTT profile other than the built-in one, as mapping endpoints.

    In the mapping's names ``ems-mqtt`` is always the built-in broker, so a
    profile of that name is never one of them, whoever's broker it reaches.
    """

    section = config.get("zendure_mqtt") if isinstance(config, dict) else None
    brokers = section.get("brokers") if isinstance(section, dict) else None
    builtin = builtin_broker_refs(config) | {BUILTIN_PROFILE_REF}
    endpoints = {}
    for ref, profile in (brokers or {}).items():
        if ref in builtin or not isinstance(profile, dict):
            continue
        if profile.get("enabled") is False or str(profile.get("source") or "local_mqtt") != "local_mqtt":
            continue
        tls = profile.get("tls") is True or profile.get("tls_mode") in ("system_ca", "insecure_no_verify")
        host, port = profile.get("host"), profile.get("port", default_mqtt_port(tls))
        if not isinstance(host, str) or not host.strip() or not isinstance(port, int) or isinstance(port, bool):
            continue
        entry = {
            "host": host.strip(),
            "port": port,
            "tls": tls,
            "tls_insecure": tls and profile.get("tls_mode") == "insecure_no_verify",
        }
        ref_name = profile.get("credentials_ref")
        if isinstance(ref_name, str) and ref_name:
            secret = credential_store.load_mqtt_broker_secret(ref_name)
            if secret is None or not secret.username:
                continue
            entry["username"], entry["password"] = secret.username, secret.password
        endpoints[ref] = entry
    return endpoints


def saved_broker_endpoints(config_dir, credential_store):
    """The brokers ``mappings.json`` remembers, each with the account its ``credentials_ref`` names in the discovery pool."""

    endpoints = {}
    for ref, entry in saved_brokers(read_mappings_document(mappings_path(config_dir))).items():
        endpoint = {key: entry[key] for key in ("host", "port", "tls", "tls_insecure")}
        if entry["credentials_ref"]:
            secret = credential_store.load_mqtt_discovery_secret(entry["credentials_ref"])
            if secret is not None and secret.username:
                endpoint["username"], endpoint["password"] = secret.username, secret.password
        endpoints[ref] = endpoint
    return endpoints


def mapping_endpoints(config, config_dir, credential_store):
    """Every broker a mapping may read besides the built-in one: the EMS's profiles, then the ones mappings remember."""

    return {**saved_broker_endpoints(config_dir, credential_store), **local_profile_endpoints(config, credential_store)}


@dataclass
class _Result:
    ok: bool
    status: str
    message: str = ""
    issues: list = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    def as_dict(self):
        return {"ok": self.ok, "status": self.status, "message": self.message, "issues": self.issues, **self.extra}


def _failure(status, message, issues=()):
    return _Result(False, status, message, list(issues))


class BuiltinBroker:
    """Settings, accounts and containers of the built-in broker for one installation.

    Every Docker call goes through the injected :class:`DockerCompose`; the port
    probes and the clock are injected too, so tests never touch a daemon.
    """

    _lock = threading.Lock()

    def __init__(
        self,
        *,
        install_root,
        config_dir,
        data_dir,
        credential_store,
        compose=None,
        admin_image=None,
        runtime_identity=None,
        port_free=None,
        port_answers=None,
        host_addresses=None,
        monotonic=time.monotonic,
        sleep=time.sleep,
        password_factory=generate_password,
        config_loader=None,
    ):
        self.install_root = str(install_root)
        self.config_dir = str(config_dir)
        self.data_dir = str(data_dir)
        self.workspace = os.path.join(self.install_root, WORKSPACE_DIRNAME)
        self.store = credential_store
        self.compose = compose or DockerCompose()
        self.admin_image = admin_image
        self.runtime_identity = runtime_identity
        self._port_free = port_free or _port_free
        self._port_answers = port_answers or mqtt_answers
        self._host_addresses = host_addresses or _this_host_addresses
        self._monotonic = monotonic
        self._sleep = sleep
        self._password_factory = password_factory
        self._config_loader = config_loader or self._read_ems_config

    # --- reading ----------------------------------------------------------

    @property
    def settings_path(self):
        return broker_settings_path(self.config_dir)

    def _read_ems_config(self):
        try:
            with open(os.path.join(self.config_dir, "config.json"), encoding="utf-8") as handle:
                config = json.load(handle)
        except (OSError, ValueError):
            return {}
        return config if isinstance(config, dict) else {}

    def load(self):
        """``(settings, issues, exists)``; no file is the default settings, switched off."""

        try:
            with open(self.settings_path, encoding="utf-8") as handle:
                document = json.load(handle)
        except FileNotFoundError:
            return default_settings(), [], False
        except (OSError, ValueError):
            return None, [_issue("mqtt_broker_settings_invalid", "broker.json cannot be read.")], True
        settings, issues = parse_settings(document)
        return settings, issues, True

    def _save(self, settings):
        raw = json.dumps(settings_document(settings), indent=2).encode("utf-8") + b"\n"
        atomic_write_bytes(self.settings_path, raw)

    def password(self, name) -> str | None:
        if name == EMS_ACCOUNT:
            secret = self.store.load_mqtt_discovery_secret(BUILTIN_CREDENTIALS_REF)
        else:
            secret = self.store.load_mqtt_broker_secret(credentials_ref_for(name))
        return secret.password if secret is not None and secret.password else None

    def _store_password(self, name, password):
        if name == EMS_ACCOUNT:
            self.store.save_mqtt_discovery_secret(
                BUILTIN_CREDENTIALS_REF, EMS_ACCOUNT, password, label="Built-in MQTT broker"
            )
        else:
            self.store.save_mqtt_broker_secret(credentials_ref_for(name), name, password)

    def discovery_credential_refs(self) -> list[str]:
        """The account discovery reads the built-in broker with, while it is on.

        Discovery finds mapped devices like any bridge's output, and a device it
        adds gets a profile with this account, which marks it as this broker.
        """

        settings, _issues, _exists = self.load()
        if settings is None or not settings.enabled or self.password(EMS_ACCOUNT) is None:
            return []
        return [BUILTIN_CREDENTIALS_REF]

    def container_states(self) -> dict:
        if not os.path.isfile(os.path.join(self.workspace, "compose.yml")):
            return {}
        try:
            rows = self.compose.ps(self.workspace)
        except DockerError:
            return {}
        return {row.get("service"): row.get("state") for row in rows if row.get("service")}

    def mappings(self):
        mappings, _issues = load_mappings_file(mappings_path(self.config_dir))
        return mappings

    def view(self) -> dict:
        """What the Admin shows: settings, saved passwords, containers, users; no secret."""

        settings, issues, exists = self.load()
        states = self.container_states()
        config = self._config_loader()
        section = config.get("zendure_mqtt") if isinstance(config.get("zendure_mqtt"), dict) else {}
        brokers = section.get("brokers") if isinstance(section.get("brokers"), dict) else {}
        if not exists and BUILTIN_PROFILE_REF in brokers:
            issues = [
                *issues,
                _issue(
                    "mqtt_broker_profile_name_reserved",
                    f"The profile {BUILTIN_PROFILE_REF} is reserved for the built-in broker; rename it.",
                ),
            ]
        accounts = []
        for account in settings.accounts if settings else ():
            accounts.append(
                {
                    "name": account.name,
                    "topic_prefix": account.topic_prefix,
                    "bridge": account.bridge,
                    "zendure": account.zendure,
                    "password_saved": self.password(account.name) is not None,
                }
            )
        topic = self._grid_topic(config, settings)
        if settings is not None:
            issues = [*issues, *policy_issues(settings, topic)]
            reader = grid_meter_reader(config, self.store) if topic else EMS_ACCOUNT
            if reader is None or reader not in (EMS_ACCOUNT, granted(settings).grid_meter_account):
                issues.append(
                    _issue(
                        "mqtt_broker_grid_meter_reader_denied",
                        f"The EMS reads the grid meter as {reader or 'anonymous'}, which may not read its protected "
                        "topic; read the meter through the built-in broker profile.",
                        "grid_meter_account",
                    )
                )
        return {
            "configured": exists,
            "settings": settings_document(settings) if settings else None,
            "issues": issues,
            "accounts": accounts,
            "containers": {
                BROKER_SERVICE: states.get(BROKER_SERVICE),
                MAPPING_SERVICE: states.get(MAPPING_SERVICE),
            },
            "running": states.get(BROKER_SERVICE) == "running",
            "profile_ref": BUILTIN_PROFILE_REF,
            "profile_users": builtin_profile_users(config, self.config_dir),
            "grid_meter_topic": topic,
        }

    def _grid_topic(self, config, settings):
        port = settings.port if settings is not None else DEFAULT_PORT
        return grid_meter_topic(config, port=port, host_addresses=self._host_addresses())

    # --- rendering --------------------------------------------------------

    def _ensure_internal_passwords(self):
        passwords = {}
        for name in INTERNAL_ACCOUNTS:
            password = self.password(name)
            if password is None:
                password = self._password_factory()
                self._store_password(name, password)
            passwords[name] = password
        return passwords

    def render(self, settings):
        """Write every file the two containers read; return issues instead of a partial set."""

        passwords = self._ensure_internal_passwords()
        issues = []
        for account in settings.accounts:
            password = self.password(account.name)
            if password is None and not settings.enabled:
                continue
            if password is None:
                issues.append(
                    _issue(
                        "mqtt_broker_account_password_missing",
                        f"The account {account.name} has no password; set one.",
                        account.name,
                    )
                )
            else:
                passwords[account.name] = password
        config = self._config_loader()
        topic = self._grid_topic(config, settings)
        try:
            acl = render_acl(granted(settings), grid_topic=topic)
        except ValueError:
            issues.append(
                _issue(
                    "mqtt_broker_grid_meter_topic_unprotectable",
                    "The grid meter topic cannot be protected; it must not contain spaces or wildcards.",
                )
            )
        identity = self.runtime_identity or (os.getuid(), os.getgid())
        if identity[0] == 0:
            issues.append(
                _issue("mqtt_broker_runs_as_root", "The Admin runs as root; the broker containers never do.")
            )
        if issues:
            return issues
        os.makedirs(os.path.join(self.workspace, "data"), exist_ok=True)
        os.makedirs(os.path.dirname(mapping_status_path(self.data_dir)), exist_ok=True)
        for directory in (BROKER_FILES_DIRNAME, MAPPING_FILES_DIRNAME):
            path = os.path.join(self.workspace, directory)
            os.makedirs(path, mode=PRIVATE_DIR_MODE, exist_ok=True)
            os.chmod(path, PRIVATE_DIR_MODE)
        files = {
            f"{BROKER_FILES_DIRNAME}/mosquitto.conf": (render_mosquitto_conf(settings), 0o644),
            f"{BROKER_FILES_DIRNAME}/acl": (acl, SECRET_FILE_MODE),
            f"{BROKER_FILES_DIRNAME}/passwd": (render_passwd(passwords), SECRET_FILE_MODE),
            "compose.yml": (
                render_compose(
                    port=settings.port,
                    admin_image=self.admin_image or "ghcr.io/basecubedev/ems-solarflow-admin:latest",
                    puid=identity[0],
                    pgid=identity[1],
                ),
                0o644,
            ),
            f"{MAPPING_FILES_DIRNAME}/mapping-credentials.json": (
                self._mapping_credentials(config, passwords[MAPPING_ACCOUNT]),
                SECRET_FILE_MODE,
            ),
        }
        for name, (text, mode) in files.items():
            atomic_write_bytes(os.path.join(self.workspace, name), text.encode("utf-8"), mode=mode)
        return []

    def _mapping_credentials(self, config, mapping_password):
        """Exactly the brokers the active mappings read, the built-in one always among them."""

        mappings = self.mappings()
        used = set(mappings.subscriptions()) if mappings is not None else set()
        endpoints = mapping_endpoints(config, self.config_dir, self.store)
        brokers = {ref: entry for ref, entry in endpoints.items() if ref in used}
        brokers[BUILTIN_PROFILE_REF] = {
            "host": BROKER_SERVICE,
            "port": CONTAINER_PORT,
            "username": MAPPING_ACCOUNT,
            "password": mapping_password,
        }
        return json.dumps({"schema_version": 1, "brokers": brokers}, indent=2, sort_keys=True) + "\n"

    def mapping_broker_refs(self):
        """The brokers a mapping may name: the built-in one, every usable local profile and the ones mappings remember."""

        return {BUILTIN_PROFILE_REF, *mapping_endpoints(self._config_loader(), self.config_dir, self.store)}

    # --- containers -------------------------------------------------------

    def _wait_for_port(self, port):
        deadline = self._monotonic() + START_TIMEOUT_SECONDS
        while self._monotonic() < deadline:
            if self._port_answers(port):
                return True
            self._sleep(0.5)
        return self._port_answers(port)

    def _mapping_wanted(self, settings):
        mappings = self.mappings()
        if mappings is None:
            return False
        active = mappings.active_devices()
        return any(device.broker_ref != BUILTIN_PROFILE_REF or settings.enabled for device in active)

    def sync_mapping_container(self, settings=None):
        """Start or stop the mapping container to match the mappings; never removes it."""

        if settings is None:
            settings, _issues, _exists = self.load()
            if settings is None:
                return _failure("settings_invalid", "broker.json cannot be read.")
        wanted = self._mapping_wanted(settings)
        state = self.container_states().get(MAPPING_SERVICE)
        try:
            if wanted:
                issues = self.render(settings)
                if issues:
                    return _failure("render_failed", "The broker files cannot be written.", issues)
            if wanted:
                self.compose.up(self.workspace, services=[MAPPING_SERVICE])
            elif not wanted and state == "running":
                self.compose.stop(self.workspace, [MAPPING_SERVICE])
        except DockerError as exc:
            return _failure(exc.code, exc.message)
        return _Result(True, "running" if wanted else "stopped")

    def reconcile(self):
        """Render and start what broker.json and the mappings ask for; ``None`` when nothing is set up.

        ``up`` leaves a running container alone unless its rendered service
        changed, which is how an Admin update reaches the mapping container's
        image and a new Mosquitto. A broker ``up`` left running re-reads the
        files just rendered, so restored passwords and a new ACL apply at once.
        A broker that is switched off is not started.
        """

        with self._one_at_a_time() as busy:
            if busy:
                return busy
            settings, issues, exists = self.load()
            if not exists and not os.path.isfile(mappings_path(self.config_dir)):
                return None
            if settings is None:
                return _failure("settings_invalid", "broker.json cannot be read.", issues)
            running = self.container_states().get(BROKER_SERVICE) == "running"
            if not settings.enabled and running:
                try:
                    self.compose.stop(self.workspace, [BROKER_SERVICE])
                except DockerError as exc:
                    return _failure(exc.code, exc.message)
            if settings.enabled:
                service = broker_service_lines(self._workspace_text("compose.yml"))
                render_issues = self.render(settings)
                if render_issues:
                    return _failure("render_failed", "The broker files cannot be written.", render_issues)
                try:
                    self.compose.up(self.workspace, services=[BROKER_SERVICE])
                    if running and broker_service_lines(self._workspace_text("compose.yml")) == service:
                        self.compose.reload(self.workspace, BROKER_SERVICE)
                except DockerError as exc:
                    return _failure(exc.code, exc.message)
            return self.sync_mapping_container(settings)

    def refresh_after_config_change(self):
        """Bring the files in line with a changed EMS config; reload a running broker whose ACL changed.

        The grid meter's topic is protected from the config, so a meter saved
        after the broker was switched on would otherwise stay open to every
        account until the Admin next starts. The mapping's broker credentials
        come from the config too, also while the built-in broker is off.
        """

        with self._lock:
            settings, issues, exists = self.load()
            if settings is None:
                return None
            if not settings.enabled:
                if not self._mapping_wanted(settings):
                    return None
                render_issues = self.render(settings)
                if render_issues:
                    return _failure("render_failed", "The mapping files cannot be written.", render_issues)
                return _Result(True, "rendered")
            acl = os.path.join(BROKER_FILES_DIRNAME, "acl")
            before = self._workspace_text(acl)
            render_issues = self.render(settings)
            if render_issues:
                return _failure("render_failed", "The broker files cannot be written.", render_issues)
            if self._workspace_text(acl) == before or self.container_states().get(BROKER_SERVICE) != "running":
                return _Result(True, "unchanged")
            try:
                self.compose.reload(self.workspace, BROKER_SERVICE)
            except DockerError as exc:
                return _failure(exc.code, exc.message)
            return _Result(True, "reloaded")

    def _workspace_text(self, name):
        try:
            with open(os.path.join(self.workspace, name), encoding="utf-8") as handle:
                return handle.read()
        except (OSError, ValueError):
            return None

    def _apply_running(self, settings, *, recreate=False):
        issues = self.render(settings)
        if issues:
            return _failure("render_failed", "The broker files cannot be written.", issues)
        if recreate:
            self.compose.up(self.workspace, services=[BROKER_SERVICE], force_recreate=True)
        else:
            self.compose.reload(self.workspace, BROKER_SERVICE)
        return _Result(True, "running")

    def enable(self):
        with self._one_at_a_time() as busy:
            if busy:
                return busy.as_dict()
            return self._enable().as_dict()

    def _enable(self):
        settings, issues, exists = self.load()
        if settings is None or issues:
            return _failure("settings_invalid", "broker.json cannot be used.", issues)
        if not exists and settings.accounts and self.password(DEFAULT_ACCOUNT) is None:
            self._store_password(DEFAULT_ACCOUNT, self._password_factory())
        candidate = replace(settings, enabled=True)
        render_issues = self.render(candidate)
        if render_issues:
            return _failure("render_failed", "The broker cannot be set up yet.", render_issues)
        running = self.container_states().get(BROKER_SERVICE) == "running"
        if not running and not self._port_free(candidate.port):
            return _failure(
                "mqtt_broker_port_in_use",
                f"Port {candidate.port} is taken by another program; choose another port.",
                [_issue("mqtt_broker_port_in_use", f"Port {candidate.port} is in use.", "port")],
            )
        try:
            self.compose.up(self.workspace, services=[BROKER_SERVICE])
        except DockerError as exc:
            return _failure(exc.code, exc.message)
        if not self._wait_for_port(candidate.port):
            try:
                self.compose.stop(self.workspace, [BROKER_SERVICE])
            except DockerError:
                pass
            return _failure("mqtt_broker_not_ready", "The broker did not start answering; it stays off.")
        self._save(candidate)
        mapping = self.sync_mapping_container(candidate)
        result = _Result(True, "running", extra={"mapping": mapping.as_dict()})
        if not exists:
            result.extra["created_account"] = DEFAULT_ACCOUNT
        return result

    def stop_impact(self, control_status=None) -> dict:
        """Who loses what when the broker stops, for the confirmation dialog."""

        config = self._config_loader()
        held = {}
        if isinstance(control_status, dict):
            for name, entry in (control_status.get("devices") or {}).items():
                if isinstance(entry, dict) and entry.get("output_limit_w") is not None:
                    held[name] = entry["output_limit_w"]
        external, zendure = [], []
        refs = builtin_broker_refs(config)
        for index, item in enumerate(config.get("devices") or []):
            if not isinstance(item, dict) or not config_entry_enabled(item):
                continue
            mqtt = item.get("mqtt") if isinstance(item.get("mqtt"), dict) else {}
            if mqtt.get("broker_ref") not in refs:
                continue
            name = str(item.get("name") or f"device {index + 1}")
            if item.get("type") == "zendure_mqtt":
                zendure.append({"name": name, "held_output_limit_w": held.get(name)})
            else:
                external.append({"name": name})
        settings, _issues, _exists = self.load()
        return {
            "external_devices": external,
            "zendure_devices": zendure,
            "grid_meter": self._grid_topic(config, settings) is not None,
            "forecast": forecast_publishes_here(config, self.config_dir),
        }

    def stop(self):
        with self._one_at_a_time() as busy:
            if busy:
                return busy.as_dict()
            return self._stop().as_dict()

    def _stop(self):
        settings, issues, exists = self.load()
        if settings is None:
            return _failure("settings_invalid", "broker.json cannot be read.", issues)
        if os.path.isfile(os.path.join(self.workspace, "compose.yml")):
            try:
                self.compose.stop(self.workspace, [BROKER_SERVICE])
            except DockerError as exc:
                return _failure(exc.code, exc.message)
        stopped = replace(settings, enabled=False)
        if exists:
            self._save(stopped)
        mapping = self.sync_mapping_container(stopped)
        return _Result(True, "stopped", extra={"mapping": mapping.as_dict()})

    # --- settings and accounts --------------------------------------------

    def update(self, changes):
        """Change port, anonymous, the grid meter account or one account's options."""

        with self._one_at_a_time() as busy:
            if busy:
                return busy.as_dict()
            return self._update(changes).as_dict()

    def _update(self, changes):
        settings, issues, exists = self.load()
        if settings is None:
            return _failure("settings_invalid", "broker.json cannot be read.", issues)
        document = settings_document(settings)
        for key in ("port", "anonymous", "grid_meter_account"):
            if key in changes:
                document[key] = changes[key]
        if "accounts" in changes:
            document["accounts"] = changes["accounts"]
        updated, problems = parse_settings(document)
        if not problems:
            topic = self._grid_topic(self._config_loader(), updated)
            before = {issue["code"] for issue in policy_issues(settings, topic)}
            problems = [issue for issue in policy_issues(updated, topic) if issue["code"] not in before]
        if problems:
            return _failure("invalid", "The change breaks a rule.", problems)
        known = {account.name for account in settings.accounts}
        for account in updated.accounts:
            if account.name not in known and self.password(account.name) is None:
                self._store_password(account.name, self._password_factory())
        result = self._persist(settings, updated)
        if result.ok:
            kept = {account.credentials_ref for account in updated.accounts}
            for ref in {credentials_ref_for(name) for name in known} - kept:
                self.store.forget_mqtt_broker_secret(ref)
        return result

    def _persist(self, before, after):
        if after.enabled and after.port != before.port and not self._port_free(after.port):
            return _failure(
                "mqtt_broker_port_in_use",
                f"Port {after.port} is taken by another program; the broker keeps port {before.port}.",
                [_issue("mqtt_broker_port_in_use", f"Port {after.port} is in use.", "port")],
            )
        if after.enabled:
            try:
                result = self._apply_running(after, recreate=after.port != before.port)
            except DockerError as exc:
                return _failure(exc.code, exc.message)
            if not result.ok:
                return result
        self._save(after)
        return _Result(True, "saved")

    def set_password(self, name, password=None):
        """Set an account's password, or generate one; return it once in the result."""

        with self._one_at_a_time() as busy:
            if busy:
                return busy.as_dict()
            settings, issues, _exists = self.load()
            if settings is None:
                return _failure("settings_invalid", "broker.json cannot be read.", issues).as_dict()
            if settings.account(name) is None:
                return _failure("mqtt_broker_account_unknown", "There is no such account.").as_dict()
            password = self._password_factory() if password is None else password
            problem = password_problem(password)
            if problem:
                return _failure(
                    "mqtt_broker_account_password_invalid",
                    problem,
                    [_issue("mqtt_broker_account_password_invalid", problem, name)],
                ).as_dict()
            self._store_password(name, password)
            if settings.enabled:
                try:
                    result = self._apply_running(settings)
                except DockerError as exc:
                    return _failure(exc.code, exc.message).as_dict()
                if not result.ok:
                    return result.as_dict()
            return _Result(True, "saved", extra={"password": password}).as_dict()

    def reveal_password(self, name):
        settings, _issues, _exists = self.load()
        if settings is None or settings.account(name) is None:
            return None
        return self.password(name)

    class _Busy:
        def __init__(self, lock):
            self.lock = lock
            self.acquired = False

        def __enter__(self):
            self.acquired = self.lock.acquire(blocking=False)
            if self.acquired:
                return None
            return _failure("busy", "Another broker action is still running; try again in a moment.")

        def __exit__(self, *_exc):
            if self.acquired:
                self.lock.release()
            return False

    def _one_at_a_time(self):
        return self._Busy(self._lock)


def _port_free(port, tables=SOCKET_TABLES) -> bool:
    """Whether no TCP socket on this host listens on ``port``, on any address.

    Docker publishes the broker on every interface. The kernel's socket tables
    answer whether that can work without binding a socket to every interface
    to find out. A host without the tables answers ``True``; ``compose up``
    then reports a taken port itself.
    """

    wanted = f":{port:04X}"
    for table in tables:
        try:
            with open(table, encoding="ascii") as handle:
                rows = [line.split() for line in handle.readlines()[1:]]
        except (OSError, ValueError):
            continue
        if any(len(row) > 3 and row[3] == TCP_LISTEN and row[1].endswith(wanted) for row in rows):
            return False
    return True


def mqtt_answers(port, host="127.0.0.1") -> bool:
    """Whether an MQTT broker answers on ``port``: a CONNACK, whatever it says.

    An open port proves nothing here. Docker's port proxy accepts a connection
    before Mosquitto in the container listens and drops it a moment later, so
    the broker counts as started only once it has answered a CONNECT.
    """

    client_id = b"ems-admin-probe"
    variable_header = b"\x00\x04MQTT\x04\x02\x00\x3c"
    payload = len(client_id).to_bytes(2, "big") + client_id
    packet = bytes([0x10, len(variable_header) + len(payload)]) + variable_header + payload
    try:
        with socket.create_connection((host, port), timeout=1.0) as sock:
            sock.sendall(packet)
            return sock.recv(1) == b"\x20"
    except OSError:
        return False


def follow_config_changes(refresh, config_path, *, wait, start=None):
    """Run ``start``, then call ``refresh`` once each time ``config.json`` changes, until ``wait()`` returns false.

    Setup, Maintenance, a System Build and a Guided Upgrade all write the
    config, and the grid meter's topic is protected from it; watching the file
    sees every writer. The first signature is taken before ``start``, so a
    write while it runs is followed too. ``config_path`` is asked each time,
    since a fresh host gets its installation only during setup.
    """

    seen = mappings_file_signature(config_path())
    if start is not None:
        start()
    while wait():
        current = mappings_file_signature(config_path())
        if current != seen:
            seen = current
            refresh()


def follow_builtin_broker_config(credential_store, *, compose=None, idle=None, start=None):
    """For the Admin's lifetime: after every write of ``config.json``, the built-in broker follows it."""

    from admin.install_context import detect_install_context

    idle = idle or threading.Event()

    def config_path():
        with contextlib.suppress(Exception):
            return detect_install_context().config_path
        return ""

    def refresh():
        try:
            result = builtin_broker_for_install(credential_store, compose=compose).refresh_after_config_change()
        except Exception as exc:
            result = _failure(type(exc).__name__, str(exc))
        if result is not None and not result.ok:
            print(f"Built-in MQTT broker: not refreshed after the config change ({result.status})", flush=True)

    follow_config_changes(refresh, config_path, wait=lambda: not idle.wait(CONFIG_FOLLOW_SECONDS), start=start)


def _this_host_addresses():
    with contextlib.suppress(Exception):
        address = host_address()
        return (address,) if address else ()
    return ()


def reconcile_builtin_broker(credential_store, *, broker=None, compose=None) -> str | None:
    """Run once when the Admin starts; a line for the log, or ``None`` when nothing is set up."""

    try:
        broker = broker or builtin_broker_for_install(credential_store, compose=compose)
        result = broker.reconcile()
    except Exception as exc:
        return f"Built-in MQTT broker: not reconciled ({type(exc).__name__})"
    if result is None:
        return None
    detail = f" ({result.message})" if not result.ok and result.message else ""
    return f"Built-in MQTT broker: {result.status}{detail}"


def converge_after_restore(broker) -> tuple[str, str]:
    """``(status, detail)`` for the restore step that renders the restored broker files and applies them."""

    try:
        result = broker.reconcile()
    except Exception as exc:
        return "warning", f"Not brought in line ({type(exc).__name__}); the Admin tries again when it starts."
    if result is None:
        return "skipped", "The built-in MQTT broker is not set up."
    if result.ok:
        return "ok", f"Built-in MQTT broker: {result.status}."
    return "warning", result.message or result.status


def admin_image_reference(environ=None) -> str:
    """The image the running Admin came from, which the mapping container runs too."""

    from admin.admin_update import admin_image_ref_from_env

    environ = os.environ if environ is None else environ
    reference = admin_image_ref_from_env(environ)
    if reference:
        return reference
    tag = str(environ.get("EMS_ADMIN_TAG") or "").strip() or "latest"
    return f"ghcr.io/basecubedev/ems-solarflow-admin:{tag}"


def host_address(detect=None) -> str | None:
    """The LAN address devices and the EMS reach the broker on, or ``None``."""

    from admin.networks import detect_network_suggestions

    suggestions = (detect or detect_network_suggestions)()
    for network in suggestions.get("networks") or []:
        if network.get("scan_recommended") and network.get("address"):
            return network["address"]
    return None


def builtin_broker_for_install(credential_store, *, context=None, compose=None):
    """The built-in broker of the installation this Admin manages."""

    from admin.install_context import detect_install_context

    context = context or detect_install_context()
    return BuiltinBroker(
        install_root=context.install_root,
        config_dir=context.config_path.parent,
        data_dir=context.data_dir,
        credential_store=credential_store,
        compose=compose,
        admin_image=admin_image_reference(),
    )

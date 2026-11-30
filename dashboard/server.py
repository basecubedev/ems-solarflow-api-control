# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
import hashlib
import json
import logging
import os
import errno
import re
import socket
import socketserver
import stat
import tempfile
import threading
import time
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, quote, unquote, urlparse

from dashboard.auth import (
    SESSION_COOKIE_NAME,
    LoginRateLimiter,
    SessionStore,
    auth_configured,
    auth_file_fingerprint,
    resolve_auth_path,
    verify_password_file,
)
from dashboard.console_address import CONSOLE_ADDRESS_NAME, read_live_console
from dashboard.forwarding import FORWARDING_KEY_NAME, ForwardingKey, forwarded_client, sent_by_console, vouched_by_console
from dashboard.https import HANDSHAKE_TIMEOUT_SECONDS, wrap_listening_socket
from dashboard.sqlite_store import SUPPORTED_RANGES
from dashboard.static_files import SHARED_ROOT_FILES, build_static_asset_index, lookup_static_asset, modern_asset_path, modern_redirect


BACKUP_FILE_RE = re.compile(r"^ems-[A-Za-z0-9._-]+\.tar\.gz(?:\.enc)?$")
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
STATIC_ASSETS = build_static_asset_index(STATIC_DIR)
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Shown when Analytics history is enabled but InfluxDB cannot be reached, so the
# operator gets the one setup command that fixes it (the EMS never starts Docker).
ANALYTICS_UNREACHABLE_HINT = (
    "Analytics history is enabled, but InfluxDB is not reachable.\n"
    "Run: python3 emsctl.py influx init"
)
# Shown when a bucket the selected range reads was never created. Each range
# reads the bucket its query profile names, so a partial schema leaves the short
# ranges working and only empties the longer ones -- which is how it goes
# unnoticed on an installation whose schema sync never completed.
ANALYTICS_SCHEMA_HINT = (
    "Analytics history is enabled, but a bucket this range reads is missing.\n"
    "Unless influxdb.auto_sync is off, the EMS creates it by itself; it checks "
    "every half hour. To create it now, use Repair analytics on the Admin "
    "console's Services page, or run: python3 emsctl.py influx sync --safe"
)
# Same symptom, opposite fix: no sync creates this bucket, because the two
# halves of the influxdb config disagree about which buckets exist.
ANALYTICS_SCHEMA_UNPLANNED_HINT = (
    "Analytics history is enabled, but this range reads a bucket that no "
    "downsampling entry creates.\n"
    "Check influxdb.query_profiles against influxdb.downsampling in config.json."
)
MAX_JSON_BODY_BYTES = 16 * 1024
BODY_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
SIGNPOST_OPEN_PATHS = frozenset({"/api/ui-config"})
LOCAL_CLIENT = "local"
SOCKET_MODE = 0o660
SOCKET_DIR_MODE = 0o750
MAX_SSE_CONNECTIONS = 8
MAX_SSE_CONNECTIONS_PER_IP = 2
SSE_MAX_CONNECTION_SECONDS = 30 * 60
SSE_HEARTBEAT_SECONDS = 15
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'none'; "
        "form-action 'self'"
    ),
    "Permissions-Policy": (
        "geolocation=(), microphone=(), camera=(), payment=(), usb=()"
    ),
}
_EXTERNAL_ROUTE_KEYS = frozenset(
    {"device_id", "device_key", "identifier", "route_id", "product_key"}
)
_EXTERNAL_NAMED_ROUTE_CONTAINERS = frozenset(
    {"devices", "diagnostic_by_route", "metrics", "sources"}
)
_EXTERNAL_CONTEXT_HISTORY_LIMIT = 4
_EXTERNAL_ALIAS_CACHE_LIMIT = 512
_EXTERNAL_IDENTITY_LOCK = threading.RLock()


def analytics_schema_gap_payload(provider, start, end):
    """Turn a failed analytics query into something the operator can act on.

    Only the bucket *this* range reads can explain *this* failure. A partial
    schema would otherwise blame every outage on itself -- a 1h query failing on
    an auth error while the downsampling buckets happen to be missing would send
    the operator to ``influx sync``, which does not fix it, and swallow the real
    error on the way.

    Returns ``None`` when that bucket exists, and when the provider cannot be
    asked at all.

    The hint depends on whether a schema sync would create the bucket at all: a
    query profile naming one that no downsampling entry produces is a config
    that disagrees with itself, and no amount of syncing fixes it.

    The provider holds its reading for a minute, so for up to that long after a
    successful sync a failure with another cause can still be answered with
    "run influx sync". That is deliberate: the alternative is a bucket probe on
    every failed request, which is the load this whole path is written to avoid,
    and the stale hint corrects itself within the minute.
    """

    try:
        needed = provider.bucket_for_range(start, end)
        missing = provider.missing_buckets(needed)
    except Exception:
        # Degrading back to the unexplained failure is the whole fault this
        # exists to remove, so it does not happen without a trace.
        logging.exception("dashboard_analytics_schema_check_failed")
        return None

    # ``None`` means the schema could not be read at all, which is not a
    # statement about any bucket.
    if missing is None or needed not in missing:
        return None

    planned = True
    try:
        planned = provider.is_planned_bucket(needed)
    except Exception:
        logging.exception("dashboard_analytics_schema_plan_check_failed")

    return {
        "available": False,
        "reason": "schema_incomplete",
        "source": "influxdb",
        "bucket": needed,
        "missing_buckets": list(missing),
        "hint": ANALYTICS_SCHEMA_HINT if planned else ANALYTICS_SCHEMA_UNPLANNED_HINT,
    }


def _split_csv(value):
    """Split a comma-separated query value into a clean list of tokens."""
    if not value:
        return []
    return [token.strip() for token in value.split(",") if token.strip()]


def _parse_time_param(value):
    """Parse a custom-range bound: epoch seconds or ISO 8601, to aware UTC."""
    from datetime import datetime, timezone

    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromtimestamp(float(text), tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _usable_external_mqtt_context(value):
    """Whether parsed config can safely anchor current device identities."""

    if not isinstance(value, dict) or not isinstance(value.get("devices"), list):
        return False
    mqtt_config = value.get("zendure_mqtt")
    mqtt_config = mqtt_config if isinstance(mqtt_config, dict) else {}
    broker_sources = {}
    top_source = str(mqtt_config.get("source") or "").strip().casefold()
    if top_source:
        broker_sources["default"] = top_source
    brokers = mqtt_config.get("brokers")
    if isinstance(brokers, dict):
        for ref, profile in brokers.items():
            if isinstance(profile, dict):
                broker_sources[str(ref).strip()] = str(
                    profile.get("source") or ""
                ).strip().casefold()

    cloud_scope_configured = "zendure_cloud_mqtt" in broker_sources.values()
    cloud_device_count = 0
    for device in value["devices"]:
        if not isinstance(device, dict):
            continue
        mqtt = device.get("mqtt")
        mqtt = mqtt if isinstance(mqtt, dict) else {}
        broker_ref = str(mqtt.get("broker_ref") or "default").strip()
        source = str(
            mqtt.get("source")
            or device.get("connection_source")
            or broker_sources.get(broker_ref)
            or ""
        ).strip().casefold()
        if source != "zendure_cloud_mqtt":
            continue
        cloud_device_count += 1
        route = mqtt.get("device_id", device.get("device_id"))
        if not isinstance(route, str) or not route.strip():
            return False

    if cloud_scope_configured:
        return cloud_device_count > 0
    return True


def _external_mqtt_config_context(server):
    """Return active or last-known-good MQTT redaction context."""

    with _EXTERNAL_IDENTITY_LOCK:
        history = getattr(server, "_external_mqtt_config_history", None)
        if not isinstance(history, list):
            history = []
            server._external_mqtt_config_history = history

        def combined_context():
            if not history:
                return None
            if len(history) == 1:
                return history[0]
            return {"redaction_contexts": list(history)}

        config_path = getattr(server, "config_path", None)
        if config_path and os.path.exists(config_path):
            try:
                with open(config_path, encoding="utf-8") as handle:
                    loaded = json.load(handle)
                if isinstance(loaded, dict) and _usable_external_mqtt_context(loaded):
                    if not history or history[-1] != loaded:
                        history.append(loaded)
                        del history[:-_EXTERNAL_CONTEXT_HISTORY_LIMIT]
                    server._external_mqtt_context_fail_closed = False
                    return combined_context()
                # A parsed but incomplete replacement is not trustworthy enough to
                # disable payload-derived masking. Retain any older context too.
                server._external_mqtt_context_fail_closed = True
                return combined_context()
            except (OSError, ValueError, TypeError):
                pass
        server._external_mqtt_context_fail_closed = not bool(history)
        return combined_context()


def _plausibly_sensitive_external_identifier(value):
    if not isinstance(value, str):
        return False
    text = value.strip()
    if len(text) <= 4:
        return False
    if len(text) >= 12 or any(character.isspace() for character in text):
        return True
    if "/" in text or re.search(r"\d{4}", text):
        return True
    return bool(re.search(r"[A-Z].*[A-Z]", text))


def _fail_closed_external_identifiers(payload, *, trusted_device_names=()):
    """Collect device-bound strings when no trusted config is available.

    The settings catalogue's defaults at ``_limits.catalogue_defaults`` are left
    out: their ``devices`` holds one set of defaults for every device, keyed by
    setting name, and read as device names a long setting name was masked
    wherever it appeared (issue #406). A key of that name anywhere else is
    walked like any other.
    """

    identifiers = {}
    trusted_device_names = set(trusted_device_names)

    def remember(value, *, forced=False):
        if isinstance(value, str) and value:
            identifiers[value] = identifiers.get(value, False) or forced

    def remember_device_label(value):
        if not isinstance(value, str):
            return
        remember(value, forced=_plausibly_sensitive_external_identifier(value))
        if value in trusted_device_names:
            return
        for token in re.findall(r"[A-Za-z0-9_.:-]+", value):
            if _plausibly_sensitive_external_identifier(token):
                remember(token, forced=True)

    def visit(node, *, device_scope=False):
        if isinstance(node, dict):
            for key, child in node.items():
                lowered = str(key).casefold()
                child_scope = device_scope or lowered == "devices"
                if lowered in _EXTERNAL_ROUTE_KEYS:
                    remember(child, forced=True)
                elif lowered in {"device", "device_name"}:
                    remember_device_label(child)
                if (
                    lowered in _EXTERNAL_NAMED_ROUTE_CONTAINERS
                    and isinstance(child, dict)
                ):
                    for named_key in child:
                        if lowered == "devices":
                            remember_device_label(named_key)
                        else:
                            remember(
                                named_key,
                                forced=lowered == "diagnostic_by_route",
                            )
                elif lowered == "devices" and isinstance(child, (list, tuple)):
                    for device_name in child:
                        remember_device_label(device_name)
                if device_scope and lowered == "name":
                    remember_device_label(child)
                visit(child, device_scope=child_scope)
        elif isinstance(node, (list, tuple)):
            for child in node:
                visit(child, device_scope=device_scope)

    visit(_without_catalogue_defaults(payload))
    return identifiers


def _without_catalogue_defaults(payload):
    """``payload`` without the settings metadata in ``_limits``: the catalogue's defaults and the writer's field specs.

    Both key their device part by field name, not by device, so a field name
    would otherwise be taken for a device name and masked.
    """

    limits = payload.get("_limits") if isinstance(payload, dict) else None
    if not isinstance(limits, dict) or not set(limits) & {"catalogue_defaults", "fields"}:
        return payload
    kept = {key: value for key, value in limits.items() if key not in ("catalogue_defaults", "fields")}
    return {**payload, "_limits": kept}


def _external_device_aliases(server, config_context=None, payload=None):
    """Return collision-free browser aliases for configured device names."""

    with _EXTERNAL_IDENTITY_LOCK:
        from ems.external_status import configured_device_names, sanitize_external_mqtt_status

        context = (
            config_context
            if isinstance(config_context, dict)
            else _external_mqtt_config_context(server)
        )
        trusted_names = configured_device_names(context)
        names = list(trusted_names)
        uncertain_names = set()
        forced_names = set()
        validation = getattr(server, "runtime_validation", None)
        validation_names = (
            validation.get("device_max_power")
            if isinstance(validation, dict)
            else None
        )
        if isinstance(validation_names, dict):
            for name in validation_names:
                if (
                    isinstance(name, str)
                    and name
                    and name not in names
                    and _plausibly_sensitive_external_identifier(name)
                ):
                    names.append(name)
                    uncertain_names.add(name)
        fail_closed = bool(
            getattr(server, "_external_mqtt_context_fail_closed", context is None)
        )
        for identifier, forced in _fail_closed_external_identifiers(
            payload, trusted_device_names=trusted_names
        ).items():
            if identifier in trusted_names:
                continue
            if not forced and not _plausibly_sensitive_external_identifier(identifier):
                continue
            if identifier not in names:
                names.append(identifier)
            uncertain_names.add(identifier)
            if forced:
                forced_names.add(identifier)

        alias_cache = getattr(server, "_external_device_alias_cache", None)
        if not isinstance(alias_cache, dict):
            alias_cache = {}
            server._external_device_alias_cache = alias_cache
        for name in alias_cache:
            if name not in names:
                names.append(name)

        groups = {}
        for name in names:
            if name in alias_cache:
                continue
            masked = sanitize_external_mqtt_status(
                name,
                sensitive_context=context,
                drop_secrets=False,
            )
            if (
                name in uncertain_names
                and masked == name
                and (
                    fail_closed
                    or name in forced_names
                )
            ):
                from ems.external_status import mask_route_identifier

                masked = mask_route_identifier(name)
            base = masked if isinstance(masked, str) and masked else "Device"
            groups.setdefault(base, []).append(name)

        reserved = set(groups) | set(names)
        raw_name_set = set(names)
        used = set(alias_cache.values())
        for base, raw_names in groups.items():
            if (
                len(raw_names) == 1
                and base not in used
                and (base == raw_names[0] or base not in raw_name_set)
            ):
                alias_cache[raw_names[0]] = base
                used.add(base)
                continue
            suffix = 1
            for raw_name in raw_names:
                candidate = f"{base} [{suffix}]"
                while candidate in reserved or candidate in used:
                    suffix += 1
                    candidate = f"{base} [{suffix}]"
                alias_cache[raw_name] = candidate
                used.add(candidate)
                suffix += 1
        while len(alias_cache) > _EXTERNAL_ALIAS_CACHE_LIMIT:
            alias_cache.pop(next(iter(alias_cache)))
        return dict(alias_cache)


def _replace_external_device_names(value, aliases):
    """Replace exact configured names in mapping keys and scalar values."""

    if isinstance(value, dict):
        result = {}
        for key, child in value.items():
            safe_key = aliases.get(key, key)
            if safe_key in result:
                base_key = str(safe_key)
                ordinal = 2
                candidate = f"{base_key} [{ordinal}]"
                while candidate in result:
                    ordinal += 1
                    candidate = f"{base_key} [{ordinal}]"
                safe_key = candidate
            result[safe_key] = _replace_external_device_names(child, aliases)
        return result
    if isinstance(value, list):
        return [_replace_external_device_names(child, aliases) for child in value]
    if isinstance(value, tuple):
        return [_replace_external_device_names(child, aliases) for child in value]
    if isinstance(value, str):
        replacements = {raw: alias for raw, alias in aliases.items() if raw != alias}
        if not replacements:
            return value
        pattern = re.compile(
            "|".join(
                re.escape(raw)
                for raw in sorted(replacements, key=len, reverse=True)
            )
        )
        return pattern.sub(lambda match: replacements[match.group(0)], value)
    return value


MAX_DEVICE_NAME_LENGTH = 128


def _plausible_device_name(name):
    """A device name a history query may carry: printable and bounded.

    The Flux escape makes any such name a plain string; a renamed or removed
    device keeps its history, so names are not limited to the current config.
    """

    return (
        isinstance(name, str)
        and 0 < len(name) <= MAX_DEVICE_NAME_LENGTH
        and not any(ord(ch) < 32 or ord(ch) == 127 for ch in name)
    )


def _device_series(raw_names, name, qualified):
    """A ``<series>@<device>`` id with its device resolved as a ``devices`` name is (``raw_names``: browser name to configured name); any other id as it is."""

    if not qualified:
        return name
    base, device = qualified
    return f"{base}@{quote(raw_names.get(device, device), safe='')}"


def _resolve_external_device_name(server, browser_name):
    aliases = _external_device_aliases(server)
    return {alias: raw for raw, alias in aliases.items()}.get(
        browser_name, browser_name
    )


def _external_mqtt_status_payload(server, payload, *, drop_secrets=True):
    """Sanitize one browser response with the active MQTT config as context."""

    with _EXTERNAL_IDENTITY_LOCK:
        config_context = _external_mqtt_config_context(server)
        aliases = _external_device_aliases(server, config_context, payload)
    aliased_payload = _replace_external_device_names(payload, aliases)

    from ems.external_status import sanitize_external_mqtt_status

    return sanitize_external_mqtt_status(
        aliased_payload,
        sensitive_context=config_context,
        drop_secrets=drop_secrets,
    )


class JsonBodyTooLarge(ValueError):
    pass


class JsonBodyLengthError(ValueError):
    pass


class SSEConnectionLimiter:
    def __init__(self, max_global, max_per_ip):
        self.max_global = int(max_global)
        self.max_per_ip = int(max_per_ip)
        self.lock = threading.Lock()
        self.total = 0
        self.by_ip = {}

    def acquire(self, remote_addr):
        remote_addr = remote_addr or "unknown"
        with self.lock:
            if self.total >= self.max_global:
                return False
            if self.by_ip.get(remote_addr, 0) >= self.max_per_ip:
                return False
            self.total += 1
            self.by_ip[remote_addr] = self.by_ip.get(remote_addr, 0) + 1
            return True

    def release(self, remote_addr):
        remote_addr = remote_addr or "unknown"
        with self.lock:
            if self.total > 0:
                self.total -= 1
            current = self.by_ip.get(remote_addr, 0)
            if current <= 1:
                self.by_ip.pop(remote_addr, None)
            else:
                self.by_ip[remote_addr] = current - 1


_HOSTNAME = re.compile(r"\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+")


def _request_hostname(header):
    """The host name of a ``Host`` header, without its port, or ``None`` when it is not a plain name or address."""

    raw = header or ""
    if "\r" in raw or "\n" in raw:
        return None
    text = raw.replace("\n", "").strip()
    name = text[: text.index("]") + 1] if text.startswith("[") and "]" in text else text.split(":", 1)[0]
    return name if _HOSTNAME.fullmatch(name) else None


def _console_sources(handler):
    """The console's origins at the host this browser asked for, while the EMS names the console.

    The dashboard page may then ask the console itself whether this browser
    reaches it, before it sends the reader there.
    """

    payload = getattr(handler, "_ui_config_payload", None)
    console = payload().get("admin_console") if payload else None
    host = _request_hostname(handler.headers.get("Host")) if getattr(handler, "headers", None) is not None else None
    if not console or not host:
        return ()
    sources = [f"http://{host}:{console['port']}"]
    if console.get("https_port"):
        sources.append(f"https://{host}:{console['https_port']}")
    return tuple(sources)


def _request_client(handler):
    """The client a limit counts: the address, or the one the Admin names with its key."""

    remote = handler.client_address[0] if handler.client_address else "unknown"
    key = getattr(handler.server, "forwarding_key", None)
    return forwarded_client(getattr(handler, "headers", None) or {}, remote, key.read() if key else None)


def _is_schedule_path(path):
    return path == "/api/schedule" or path.startswith("/api/schedule/")


class DashboardHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    @property
    def runtime_validation(self):
        """The runtime validation context; a live one (``LiveValidationContext``) is asked for its current."""

        value = self.__dict__.get("_runtime_validation")
        return value() if callable(value) else value

    @runtime_validation.setter
    def runtime_validation(self, value):
        self.__dict__["_runtime_validation"] = value

    def __init__(
        self,
        address,
        handler,
        store,
        runtime_state=None,
        auth_file=None,
        https_active=False,
        session_timeout_seconds=1800,
        session_absolute_max_seconds=43200,
        runtime_validation=None,
        config_path=None,
        runtime_state_path=None,
        log_buffer=None,
        log_redaction=False,
        animation_mode="normal",
        sse_max_connections=MAX_SSE_CONNECTIONS,
        sse_max_connections_per_ip=MAX_SSE_CONNECTIONS_PER_IP,
        sse_max_connection_seconds=SSE_MAX_CONNECTION_SECONDS,
        schedule_api=None,
        device_settings=None,
        signpost=False,
        built_devices=None,
    ):
        super().__init__(address, handler)
        self.signpost = bool(signpost)
        self.store = store
        self.runtime_state = runtime_state
        self.schedule_api = schedule_api
        self.device_settings = device_settings
        self.built_devices = None if built_devices is None else frozenset(built_devices)
        self.log_buffer = log_buffer
        self.log_redaction = bool(log_redaction)
        # UI-only hint for the frontend bootstrap (no control/auth impact).
        self.animation_mode = (
            animation_mode if animation_mode in ("normal", "reduced", "off")
            else "normal"
        )
        self.auth_file = auth_file or resolve_auth_path(BASE_DIR)
        self.https_active = bool(https_active)
        self.config_dir = os.path.dirname(os.fspath(config_path)) if config_path else os.path.dirname(os.fspath(self.auth_file))
        self.forwarding_key = ForwardingKey(os.path.join(self.config_dir, FORWARDING_KEY_NAME))
        # Paths the diagnose endpoints use to build service args. runtime_state_path
        # falls back to the RuntimeState object's own path when not supplied.
        self.config_path = config_path
        self.runtime_state_path = runtime_state_path or getattr(
            runtime_state, "path", None
        )
        # Single-flight guard so diagnose runs (esp. the hardware profile, which
        # makes network probes) cannot be hammered concurrently.
        self.diagnose_lock = threading.Lock()
        # Serializes maintenance ops (backup/restore/config upgrade) so they
        # never run concurrently and corrupt files mid-write.
        self.maintenance_lock = threading.Lock()
        self.sessions = SessionStore(
            timeout_seconds=session_timeout_seconds,
            absolute_max_seconds=session_absolute_max_seconds,
        )
        self.login_limiter = LoginRateLimiter()
        if not runtime_validation:
            from ems.runtime_commands import build_validation_context

            runtime_validation = build_validation_context(runtime_state=runtime_state)
        self.runtime_validation = runtime_validation
        # Capture redaction context while the startup config is known-good.
        # Later atomic replacement/read failures retain this last-good copy.
        _external_mqtt_config_context(self)
        self.sse_limiter = SSEConnectionLimiter(
            sse_max_connections,
            sse_max_connections_per_ip,
        )
        self.sse_max_connection_seconds = int(sse_max_connection_seconds)
        # Two independent history sources, built lazily and cached:
        #
        # - ``sqlite_history_provider`` always reads the local SQLite snapshot
        #   store. It backs the lightweight Aggregate/Devices history charts
        #   (``/api/history/series``) and is always available, with no external
        #   dependency. InfluxDB never silently replaces it.
        # - ``analytics_provider`` is the optional InfluxDB-backed long-term
        #   analytics source (``/api/analytics/series``). It is ``None`` unless
        #   InfluxDB is explicitly enabled in config; the dashboard then shows a
        #   clean "not configured" state instead of broken charts.
        self._sqlite_provider = None
        self._analytics_provider = None
        self._analytics_built = False
        self._history_provider_lock = threading.Lock()

    def sqlite_history_provider(self):
        """SQLite snapshot provider for the operational history charts."""
        with self._history_provider_lock:
            if self._sqlite_provider is None:
                from ems.history.provider import SqliteHistoryProvider

                self._sqlite_provider = SqliteHistoryProvider(
                    getattr(self.store, "path", None)
                )
            return self._sqlite_provider

    def analytics_provider(self):
        """InfluxDB analytics provider, or ``None`` when not configured.

        Returns ``None`` (rather than falling back to SQLite) so the Analytics
        tab can render a dedicated unavailable state and the two data sources
        never get mixed.
        """
        with self._history_provider_lock:
            if not self._analytics_built:
                self._analytics_provider = self._build_analytics_provider()
                self._analytics_built = True
            return self._analytics_provider

    def _build_analytics_provider(self):
        influx_cfg = self._influx_config()
        if not (influx_cfg and influx_cfg.get("enabled")):
            return None
        try:
            from ems.history.influx_provider import InfluxHistoryProvider

            return InfluxHistoryProvider(influx_cfg)
        except Exception:
            logging.exception("failed to build InfluxDB analytics provider")
            return None

    def _influx_config(self):
        if not (self.config_path and os.path.exists(self.config_path)):
            return None
        try:
            with open(self.config_path, encoding="utf-8") as handle:
                raw_config = json.load(handle)
            from ems.config import resolve_influxdb_config

            return resolve_influxdb_config(raw_config)
        except Exception:
            return None


class DashboardSocketServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    """The dashboard server's way in through a local socket file, for the Admin console.

    It runs the same handler on the network server's state (store, sessions,
    locks and limits), so the two ways in are one server. It is never a
    signpost: only a process that may open the file reaches it.
    """

    daemon_threads = True
    https_active = False
    local_socket = True

    def __init__(self, path, handler, network):
        object.__setattr__(self, "network", network)
        super().__init__(os.fspath(path), handler)
        object.__setattr__(self, "_started", True)

    def get_request(self):
        request, _ = self.socket.accept()
        return request, (LOCAL_CLIENT, 0)

    def __getattr__(self, name):
        if name in ("network", "_started"):
            raise AttributeError(name)
        return getattr(self.network, name)

    def __setattr__(self, name, value):
        """What the handler keeps on the server later lands on the network server, so both ways in share it."""

        if not getattr(self, "_started", False) or name in vars(self):
            object.__setattr__(self, name, value)
        else:
            setattr(self.network, name, value)


class DashboardRequestHandler(BaseHTTPRequestHandler):
    server_version = "EMSDashboard/1.0"
    timeout = HANDSHAKE_TIMEOUT_SECONDS

    def finish(self):
        """Read the body a request declared and no handler read, then close.

        A request refused before its body is read, such as a refresh without a
        valid session, would otherwise close with the body unread, and a client
        still sending it -- the console forwarding over the socket -- meets a
        broken pipe instead of the answer. The read is bounded by the body
        limit and the connection's timeout.
        """
        try:
            self._drain_request_body()
        except (OSError, ValueError):
            pass
        super().finish()

    def _drain_request_body(self):
        if getattr(self, "_request_body_read", False) or getattr(self, "command", None) not in BODY_METHODS:
            return
        if getattr(self, "headers", None) is None:
            return
        length = self._json_body_length()
        if length > 0:
            self.rfile.read(length)
        self._request_body_read = True

    def end_headers(self):
        if not getattr(self, "_security_headers_sent", False):
            self._send_security_headers()
        super().end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        if self._refused_by_signpost(parsed.path):
            return

        if parsed.path == "/api/live":
            self._send_json(
                _external_mqtt_status_payload(
                    self.server, self.server.store.latest()
                )
            )
            return

        if parsed.path == "/api/history":
            query = parse_qs(parsed.query)
            range_name = query.get("range", ["6h"])[0]

            if range_name not in SUPPORTED_RANGES:
                self._send_json(
                    {
                        "error": "unsupported_range",
                        "supported": sorted(SUPPORTED_RANGES.keys()),
                    },
                    status=400,
                )
                return

            self._send_json(
                _external_mqtt_status_payload(
                    self.server,
                    {
                        "range": range_name,
                        "items": self.server.store.history(range_name),
                    },
                )
            )
            return

        if parsed.path == "/api/history/series":
            self._handle_history_series(parse_qs(parsed.query))
            return

        if parsed.path == "/api/analytics/status":
            self._handle_analytics_status()
            return

        if parsed.path == "/api/analytics/series":
            self._handle_analytics_series(parse_qs(parsed.query))
            return

        if parsed.path == "/api/energy-stats":
            self._send_json(
                _external_mqtt_status_payload(
                    self.server, self.server.store.energy_summary()
                )
            )
            return

        if parsed.path == "/api/ui-config":
            # Read-only UI bootstrap hints (no auth/control/runtime impact).
            self._send_json(self._ui_config_payload())
            return

        if parsed.path == "/api/auth/status":
            self._send_json(self._auth_status_payload())
            return

        if _is_schedule_path(parsed.path):
            self._handle_schedule("GET", parsed)
            return

        if parsed.path == "/api/runtime":
            from ems.runtime_commands import attach_limits, runtime_payload

            self._send_json(
                _external_mqtt_status_payload(
                    self.server,
                    attach_limits(
                        _built_devices_only(self.server, runtime_payload(self.server.runtime_state)),
                        self.server.runtime_validation,
                        _offered_device_settings(self.server),
                        getattr(self.server.runtime_state, "defaults", None),
                    ),
                )
            )
            return

        if parsed.path == "/api/events":
            self._send_events()
            return

        if parsed.path == "/api/diagnose":
            self._handle_diagnose(parse_qs(parsed.query, keep_blank_values=True))
            return

        if parsed.path == "/api/diagnose/support-bundle":
            self._handle_support_bundle()
            return

        if parsed.path == "/api/logs":
            self._handle_logs(parse_qs(parsed.query))
            return

        if parsed.path == "/api/maintenance/status":
            self._handle_maintenance_status()
            return

        if parsed.path == "/api/maintenance/backups":
            self._handle_maintenance_backups()
            return

        if parsed.path == "/api/maintenance/config-upgrade":
            self._handle_maintenance_config_upgrade()
            return

        self._send_static(parsed.path, parsed.query)

    def do_POST(self):
        parsed = urlparse(self.path)
        if self._refused_by_signpost(parsed.path):
            return

        if parsed.path == "/api/auth/login":
            self._handle_login()
            return

        if parsed.path == "/api/auth/logout":
            self._handle_logout()
            return

        if parsed.path == "/api/auth/refresh":
            self._handle_refresh()
            return

        if parsed.path == "/api/logs/level":
            self._handle_set_log_level()
            return

        if parsed.path == "/api/maintenance/backups/create":
            self._handle_maintenance_backup_create()
            return

        if parsed.path == "/api/maintenance/backups/inspect":
            self._handle_maintenance_backup_inspect()
            return

        if parsed.path == "/api/maintenance/backups/restore-plan":
            self._handle_maintenance_restore_plan()
            return

        if parsed.path == "/api/maintenance/backups/restore":
            self._handle_maintenance_restore()
            return

        if parsed.path == "/api/maintenance/config-upgrade/apply":
            self._handle_maintenance_config_upgrade_apply()
            return

        if _is_schedule_path(parsed.path):
            self._handle_schedule("POST", parsed)
            return

        self._send_json({"error": "read_only"}, status=405)

    def do_PUT(self):
        parsed = urlparse(self.path)
        if self._refused_by_signpost(parsed.path):
            return

        if _is_schedule_path(parsed.path):
            self._handle_schedule("PUT", parsed)
            return

        self._send_json({"error": "read_only"}, status=405)

    def do_PATCH(self):
        parsed = urlparse(self.path)
        if self._refused_by_signpost(parsed.path):
            return

        if parsed.path.startswith("/api/runtime/"):
            self._handle_runtime_patch(parsed.path)
            return

        if _is_schedule_path(parsed.path):
            self._handle_schedule("PATCH", parsed)
            return

        self._send_json({"error": "read_only"}, status=405)

    def do_DELETE(self):
        parsed = urlparse(self.path)
        if self._refused_by_signpost(parsed.path):
            return

        if _is_schedule_path(parsed.path):
            self._handle_schedule("DELETE", parsed)
            return

        self._send_json({"error": "read_only"}, status=405)

    def _handle_schedule(self, method, parsed):
        """Schedule routes: a session to read, a session and CSRF to change."""

        if method == "GET":
            auth_error = self._require_read_auth()
            body = {}
        else:
            body_error = self._json_body_preflight()
            if body_error:
                self._send_json(body_error[0], status=body_error[1])
                return
            auth_error = self._require_write_auth()
            body = None
        if auth_error:
            self._send_json(auth_error[0], status=auth_error[1])
            return
        if self.server.schedule_api is None:
            self._send_json({"error": "schedule_unavailable"}, status=404)
            return
        if body is None:
            try:
                body = self._read_json_body()
            except ValueError as exc:
                self._send_json({"error": "bad_request", "message": str(exc)}, status=400)
                return
        status, payload = self.server.schedule_api.handle(method, parsed.path, body, parsed.query)
        self._send_json(payload, status=status)

    def log_message(self, fmt, *args):
        logging.debug("dashboard_http " + fmt, *args)

    def _send_json(self, payload, status=200, headers=None):
        body = json.dumps(payload, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self._send_security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Pragma", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _send_security_headers(self, connect=()):
        self._security_headers_sent = True
        for key, value in SECURITY_HEADERS.items():
            if key == "Content-Security-Policy" and connect:
                value = value.replace("connect-src 'self'", "connect-src 'self' " + " ".join(connect))
            self.send_header(key, value)

    def _read_json_body(self):
        length = self._json_body_length()
        if length <= 0:
            return {}

        self._request_body_read = True
        try:
            raw = self.rfile.read(length)
            payload = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise ValueError("request body must be valid JSON") from exc

        if not isinstance(payload, dict):
            raise ValueError("request body must be a JSON object")

        return payload

    def _auth_status_payload(self):
        configured = self._auth_configured()
        session = self._current_session() if configured else None
        authenticated = session is not None or (configured and self._vouched_by_console())
        payload = {
            "auth_configured": configured,
            "authenticated": authenticated,
            "write_mode_available": configured,
            "write_mode_active": authenticated,
        }
        if session is not None:
            payload["csrf_token"] = session.csrf_token
            if session.expires_at is None:
                payload["session_expires_in_seconds"] = None
            else:
                remaining = session.expires_at - self.server.sessions.time_fn()
                payload["session_expires_in_seconds"] = max(0, int(remaining))
        return payload

    def _auth_configured(self):
        try:
            return auth_configured(self.server.auth_file)
        except ValueError:
            logging.warning("dashboard_auth_file_invalid path=%s", self.server.auth_file)
            return False

    def _handle_login(self):
        remote = _request_client(self)

        body_error = self._json_body_preflight()
        if body_error:
            self._send_json(body_error[0], status=body_error[1])
            return

        if not self._auth_configured():
            self._send_json({"error": "invalid_password"}, status=403)
            return

        if not self.server.login_limiter.try_attempt(remote):
            self._send_json({"error": "login_rate_limited"}, status=429)
            return

        try:
            payload = self._read_json_body()
        except JsonBodyTooLarge as exc:
            self._send_json(
                {"error": "request_too_large", "message": str(exc)},
                status=413,
            )
            return
        except JsonBodyLengthError as exc:
            self._send_json({"error": "bad_request", "message": str(exc)}, status=400)
            return
        except ValueError as exc:
            self._send_json({"error": "bad_request", "message": str(exc)}, status=400)
            return

        password = payload.get("password")
        if not isinstance(password, str) or not verify_password_file(
            self.server.auth_file,
            password,
        ):
            self._send_json({"error": "invalid_password"}, status=403)
            return

        self.server.login_limiter.reset(remote)
        session = self.server.sessions.create(
            credential=auth_file_fingerprint(self.server.auth_file)
        )
        self._send_json(
            {
                **self._auth_status_payload(),
                "authenticated": True,
                "write_mode_active": True,
                "csrf_token": session.csrf_token,
            },
            headers={
                "Set-Cookie": self._session_cookie(session.session_id),
            },
        )

    def _handle_logout(self):
        session_id = self._session_cookie_value()
        self.server.sessions.destroy(session_id)
        self._send_json(
            self._auth_status_payload(),
            headers={
                "Set-Cookie": self._expired_session_cookie(),
            },
        )

    def _handle_refresh(self):
        # Genuine-activity heartbeat: slide the idle timeout (bounded by the
        # absolute cap). Treated as a state change, so it needs the full
        # write-auth path (valid session + matching CSRF token); background
        # polling, which carries no CSRF token, can never renew a session.
        body_error = self._json_body_preflight()
        if body_error:
            self._send_json(body_error[0], status=body_error[1])
            return

        auth_error = self._require_write_auth()
        if auth_error:
            self._send_json(auth_error[0], status=auth_error[1])
            return

        self.server.sessions.touch(self._session_cookie_value())
        self._send_json(self._auth_status_payload())

    DIAGNOSE_PROFILES = (
        "install",
        "deep",
        "hardware",
        "control",
        "control_quality",
    )

    def _resolve_series_query(self, query, per_device=False):
        """Parse range/start/end/series/devices from a series request.

        Returns ``(range_name, start, end, series, devices)`` on success, or
        ``None`` after already sending the appropriate 400 error response.
        ``per_device`` keeps ``<series>@<device>`` ids.
        """
        from ems.history.provider import (
            HISTORY_RANGE_SECONDS,
            normalize_series,
            resolve_range,
        )

        range_name = query.get("range", ["24h"])[0]
        start_param = query.get("start", [None])[0]
        end_param = query.get("end", [None])[0]

        if start_param is not None or end_param is not None:
            # Custom date range: explicit start/end bounds override the token.
            start = _parse_time_param(start_param)
            end = _parse_time_param(end_param)
            if start is None or end is None or start >= end:
                self._send_json({"error": "invalid_range"}, status=400)
                return None
            range_name = "custom"
        elif range_name in HISTORY_RANGE_SECONDS:
            start, end = resolve_range(range_name)
        else:
            self._send_json(
                {
                    "error": "unsupported_range",
                    "supported": sorted(HISTORY_RANGE_SECONDS.keys()),
                },
                status=400,
            )
            return None

        series = normalize_series(_split_csv(query.get("series", [None])[0]), per_device=per_device)
        browser_devices = _split_csv(query.get("devices", [None])[0])
        devices = (
            [
                _resolve_external_device_name(self.server, name)
                for name in browser_devices
            ]
            if browser_devices
            else None
        )
        return range_name, start, end, series, devices

    def _serve_series(self, provider, query, *, log_label, diagnose=None, annotate=None, per_device=False):
        from ems.history.provider import decimate_history_result, device_of_series

        parsed = self._resolve_series_query(query, per_device=per_device)
        if parsed is None:
            return
        range_name, start, end, asked, devices = parsed
        qualified = {name: device_of_series(name) for name in asked}
        raw_names = {alias: raw for raw, alias in _external_device_aliases(self.server).items()} if any(qualified.values()) else {}
        resolved = {}
        for name in asked:
            resolved.setdefault(_device_series(raw_names, name, qualified[name]), []).append(name)
        series = list(resolved)
        named = [*(devices or ()), *(qualified[1] for qualified in map(device_of_series, series) if qualified)]
        if getattr(provider, "name", "") != "sqlite" and not all(
            _plausible_device_name(name) for name in named
        ):
            self._send_json(
                {"error": "invalid_device", "message": "A device name is not valid."},
                status=400,
            )
            return

        try:
            result = provider.query(start, end, devices=devices, series=series)
        except Exception:
            logging.exception("%s series query failed", log_label)
            # A 503 reaches the browser as an empty chart and no explanation, so
            # a cause the operator can act on is sent as a 200 info state
            # instead -- the same shape an unconfigured backend already uses.
            info = diagnose(start, end) if diagnose else None
            if info:
                self._send_json(info)
                return
            self._send_json({"error": "history_unavailable"}, status=503)
            return

        decimate_history_result(result)
        result.series = {
            asked_name: values
            for name, values in result.series.items()
            for asked_name in resolved.get(name, [name])
        }
        if annotate is not None:
            annotate(result, start, end)
        payload = result.to_dict()
        payload["range"] = range_name
        self._send_json(_external_mqtt_status_payload(self.server, payload))

    def _handle_history_series(self, query):
        # Lightweight operational history for the Aggregate/Devices charts.
        # Always backed by the local SQLite snapshot store: InfluxDB never
        # replaces this source, so these views work with zero external
        # dependencies and remain the default experience.
        self._serve_series(
            self.server.sqlite_history_provider(),
            query,
            log_label="history",
            annotate=self._annotate_history_retention,
        )

    def _annotate_history_retention(self, result, start, end):
        """Name the retention when the range asks for more than the store keeps."""

        hours = getattr(self.server.store, "retention_hours", None)
        if isinstance(hours, int) and (end - start).total_seconds() > hours * 3600:
            result.meta["retention_hours"] = hours

    def _handle_analytics_status(self):
        provider = self.server.analytics_provider()
        available = bool(provider and provider.available())
        payload = {"available": available, "provider": "influxdb"}
        if not provider:
            payload["reason"] = "not_configured"
        elif not available:
            payload["reason"] = "unreachable"
            payload["hint"] = ANALYTICS_UNREACHABLE_HINT
        self._send_json(payload)

    def _handle_analytics_series(self, query):
        # Long-term analytics, backed exclusively by InfluxDB. When InfluxDB is
        # not configured (or configured but unreachable) we return a 200 with an
        # explicit unavailable marker so the Analytics tab can show a clean info
        # state with an actionable hint instead of an error/broken chart.
        provider = self.server.analytics_provider()
        if not provider:
            self._send_json(
                {
                    "available": False,
                    "reason": "not_configured",
                    "source": "influxdb",
                }
            )
            return
        if not provider.available():
            self._send_json(
                {
                    "available": False,
                    "reason": "unreachable",
                    "source": "influxdb",
                    "hint": ANALYTICS_UNREACHABLE_HINT,
                }
            )
            return
        self._serve_series(
            provider,
            query,
            log_label="analytics",
            diagnose=lambda start, end: analytics_schema_gap_payload(
                provider, start, end
            ),
            per_device=True,
        )

    def _diagnose_args(self):
        # The browser never supplies paths or sampling: paths come from the
        # server's known config/runtime locations and sample_seconds is forced
        # to 0 so the handler can never block on diagnose_control_samples().
        return SimpleNamespace(
            config=self.server.config_path,
            runtime_state=self.server.runtime_state_path,
            dashboard_auth=self.server.auth_file,
            sample_seconds=0,
            output=None,
        )

    def _handle_diagnose(self, query):
        auth_error = self._require_read_auth()
        if auth_error:
            self._send_json(auth_error[0], status=auth_error[1])
            return

        profile_values = query.get("profile")
        profile = profile_values[0] if profile_values else None
        if profile not in self.DIAGNOSE_PROFILES:
            self._send_json(
                {"error": "invalid_profile", "supported": list(self.DIAGNOSE_PROFILES)},
                status=400,
            )
            return

        if not self.server.diagnose_lock.acquire(blocking=False):
            self._send_json({"error": "diagnose_busy"}, status=429)
            return

        try:
            from ems import diagnostics

            runner = {
                "install": diagnostics.run_install_diagnosis,
                "deep": diagnostics.run_deep_diagnosis,
                "hardware": diagnostics.run_hardware_diagnosis,
                "control": diagnostics.run_control_diagnosis,
                "control_quality": diagnostics.run_control_quality_diagnosis,
            }[profile]
            report = runner(self._diagnose_args())
            report["profile"] = profile
            redacted = diagnostics.diagnose_redact_report_for_http(report)
            failed = False
        except Exception:
            logging.exception("dashboard_diagnose_failed profile=%s", profile)
            failed = True
        finally:
            self.server.diagnose_lock.release()
        if failed:
            self._send_json({"error": "diagnose_failed"}, status=500)
            return

        # The diagnostics redactor retains secret-shaped fields with an
        # explicit ``<redacted>`` value; preserve that stable schema while the
        # central MQTT boundary masks routes/topics and mapping keys.
        self._send_json(
            _external_mqtt_status_payload(
                self.server, redacted, drop_secrets=False
            )
        )

    def _handle_support_bundle(self):
        auth_error = self._require_read_auth()
        if auth_error:
            self._send_json(auth_error[0], status=auth_error[1])
            return

        if not self.server.diagnose_lock.acquire(blocking=False):
            self._send_json({"error": "diagnose_busy"}, status=429)
            return

        tmp_path = None
        try:
            from ems import diagnostics

            args = self._diagnose_args()
            # Build a complete read-only report (all profiles) for the bundle.
            args.deep = True
            args.control = True
            args.control_quality = True
            args.hardware = True
            args.support_bundle = True
            report = diagnostics.run_diagnosis(args)

            config_data, _ = diagnostics.diagnose_json_file(
                report["project"]["config_path"]
            )
            # Server-chosen tempfile only — never an output path from the browser.
            fd, tmp_path = tempfile.mkstemp(prefix="ems-support-", suffix=".zip")
            os.close(fd)
            args.output = tmp_path
            diagnostics.diagnose_write_support_bundle(
                report,
                args,
                config_data if isinstance(config_data, dict) else {},
                report["project"]["runtime_state_path"],
            )
            with open(tmp_path, "rb") as f:
                body = f.read()
            failed = False
        except Exception:
            logging.exception("dashboard_support_bundle_failed")
            failed = True
        finally:
            self.server.diagnose_lock.release()
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
        if failed:
            self._send_json({"error": "support_bundle_failed"}, status=500)
            return

        timestamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        filename = f"ems-support-{timestamp}.zip"
        self.send_response(200)
        self._send_security_headers()
        self.send_header("Content-Type", "application/zip")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Pragma", "no-cache")
        self.send_header(
            "Content-Disposition", f'attachment; filename="{filename}"'
        )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    LOG_LEVELS = {
        "DEBUG": 10,
        "INFO": 20,
        "WARNING": 30,
        "ERROR": 40,
        "CRITICAL": 50,
    }
    MAX_LOG_LINES = 1000

    def _handle_logs(self, query):
        auth_error = self._require_read_auth()
        if auth_error:
            self._send_json(auth_error[0], status=auth_error[1])
            return

        try:
            after = self._log_int_param(query, "after", minimum=0)
            limit = self._log_int_param(
                query, "limit", default=self.MAX_LOG_LINES, minimum=0
            )
        except ValueError as exc:
            self._send_json({"error": "bad_request", "message": str(exc)}, status=400)
            return
        if limit is None or limit > self.MAX_LOG_LINES:
            limit = self.MAX_LOG_LINES

        min_levelno = None
        level = (query.get("level", [None]) or [None])[0]
        if level:
            min_levelno = self.LOG_LEVELS.get(str(level).upper())
            if min_levelno is None:
                self._send_json(
                    {"error": "bad_request", "message": "unknown level"},
                    status=400,
                )
                return

        buffer = self.server.log_buffer
        if buffer is None:
            self._send_json({"lines": [], "cursor": 0, "dropped": False})
            return

        result = buffer.get_lines(after=after, limit=limit, min_levelno=min_levelno)
        if self.server.log_redaction:
            from ems import diagnostics

            for line in result["lines"]:
                line["message"] = diagnostics.diagnose_redact_text(line["message"])
        # Current runtime verbosity of the service so the UI can reflect it.
        result["service_level"] = logging.getLevelName(
            logging.getLogger().getEffectiveLevel()
        )
        self._send_json(_external_mqtt_status_payload(self.server, result))

    def _handle_set_log_level(self):
        # Changing the service's runtime log verbosity is a state change, so it
        # needs the full write-auth path (valid session + CSRF). It sets the root
        # logger level, affecting every handler (the ring buffer and stderr).
        body_error = self._json_body_preflight()
        if body_error:
            self._send_json(body_error[0], status=body_error[1])
            return

        auth_error = self._require_write_auth()
        if auth_error:
            self._send_json(auth_error[0], status=auth_error[1])
            return

        try:
            payload = self._read_json_body()
        except JsonBodyTooLarge as exc:
            self._send_json({"error": "request_too_large", "message": str(exc)}, status=413)
            return
        except (JsonBodyLengthError, ValueError) as exc:
            self._send_json({"error": "bad_request", "message": str(exc)}, status=400)
            return

        level = payload.get("level")
        levelno = self.LOG_LEVELS.get(str(level).upper()) if level else None
        if levelno is None:
            self._send_json(
                {"error": "bad_request", "message": "unknown level"}, status=400
            )
            return

        logging.getLogger().setLevel(levelno)
        logging.info("event=dashboard_log_level_changed level=%s", logging.getLevelName(levelno))
        self._send_json({"service_level": logging.getLevelName(levelno)})

    def _log_int_param(self, query, name, default=None, minimum=None):
        raw = (query.get(name, [None]) or [None])[0]
        if raw is None or raw == "":
            return default
        try:
            value = int(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{name} must be an integer") from exc
        if minimum is not None and value < minimum:
            raise ValueError(f"{name} must be >= {minimum}")
        return value

    def _maintenance_paths(self):
        return {
            "base_dir": BASE_DIR,
            "config_path": self.server.config_path,
            "runtime_state_path": self.server.runtime_state_path,
            "dashboard_auth_path": self.server.auth_file,
        }

    def _handle_maintenance_status(self):
        auth_error = self._require_read_auth()
        if auth_error:
            self._send_json(auth_error[0], status=auth_error[1])
            return
        from dashboard import maintenance

        try:
            payload = maintenance.maintenance_status(self.server.config_path, BASE_DIR)
        except maintenance.MaintenanceError as exc:
            self._send_json({"error": exc.code, "message": str(exc)}, status=exc.status)
            return
        self._send_json(payload)

    def _handle_maintenance_backups(self):
        auth_error = self._require_read_auth()
        if auth_error:
            self._send_json(auth_error[0], status=auth_error[1])
            return
        from dashboard import maintenance

        try:
            payload = maintenance.list_backups(BASE_DIR)
        except maintenance.MaintenanceError as exc:
            self._send_json({"error": exc.code, "message": str(exc)}, status=exc.status)
            return
        self._send_json(payload)

    def _handle_maintenance_config_upgrade(self):
        auth_error = self._require_read_auth()
        if auth_error:
            self._send_json(auth_error[0], status=auth_error[1])
            return
        from dashboard import maintenance

        try:
            config = maintenance.load_config(self.server.config_path)
            payload = maintenance.config_upgrade_plan(
                config, BASE_DIR, self.server.config_path
            )
        except maintenance.MaintenanceError as exc:
            self._send_json({"error": exc.code, "message": str(exc)}, status=exc.status)
            return
        self._send_json(payload)

    def _validated_backup_file_name(self, value):
        if (
            not isinstance(value, str)
            or not value
            or os.path.basename(value) != value
            or "/" in value
            or "\\" in value
            or ".." in value
            or os.path.isabs(value)
            or not BACKUP_FILE_RE.match(value)
        ):
            raise ValueError("invalid backup file name")
        return value

    def _handle_maintenance_backup_inspect(self):
        # POST (not GET) so an encrypted backup's password can travel in the
        # JSON body instead of the URL. Reads no state, but takes the full
        # write-auth path because it may carry a password.
        payload = self._maintenance_write_body()
        if payload is None:
            return
        from dashboard import maintenance

        try:
            file_name = self._validated_backup_file_name(payload.get("file"))
        except ValueError as exc:
            self._send_json(
                {"error": "invalid_backup_name", "message": str(exc)},
                status=400,
            )
            return
        password = payload.get("password") or None
        try:
            result = maintenance.inspect_backup(BASE_DIR, file_name, password=password)
        except maintenance.MaintenanceError as exc:
            self._send_json({"error": exc.code, "message": str(exc)}, status=exc.status)
            return
        self._send_json(result)

    def _handle_maintenance_backup_create(self):
        from dashboard import maintenance

        payload = self._maintenance_write_body()
        if payload is None:
            return
        backup_type = payload.get("type")
        if not isinstance(backup_type, str) or backup_type not in maintenance.BACKUP_TYPES:
            self._send_json(
                {"error": "unknown_backup_type", "supported": list(maintenance.BACKUP_TYPES)},
                status=400,
            )
            return

        def run():
            config = maintenance.load_config(self.server.config_path)
            return maintenance.create_backup(
                backup_type, config, **self._maintenance_paths()
            )

        self._run_maintenance_locked(run, error_code="backup_failed")

    def _handle_maintenance_restore_plan(self):
        from dashboard import maintenance

        payload = self._maintenance_write_body()
        if payload is None:
            return
        file_name = payload.get("file")
        password = payload.get("password") or None

        def run():
            config = maintenance.load_config(self.server.config_path)
            return maintenance.restore_plan(
                file_name=file_name,
                password=password,
                config=config,
                **self._maintenance_paths(),
            )

        self._run_maintenance_locked(run, error_code="restore_plan_failed")

    def _handle_maintenance_restore(self):
        from dashboard import maintenance

        payload = self._maintenance_write_body()
        if payload is None:
            return
        file_name = payload.get("file")
        password = payload.get("password") or None

        def run():
            config = maintenance.load_config(self.server.config_path)
            return maintenance.restore(
                BASE_DIR,
                file_name,
                password,
                config,
                confirm_preview=bool(payload.get("confirm_preview")),
                confirm_restore=bool(payload.get("confirm_restore")),
                confirm_replace=bool(payload.get("confirm_replace")),
                config_path=self.server.config_path,
                runtime_state_path=self.server.runtime_state_path,
                dashboard_auth_path=self.server.auth_file,
                store=self.server.store,
            )

        self._run_maintenance_locked(run, error_code="restore_failed")

    def _handle_maintenance_config_upgrade_apply(self):
        from dashboard import maintenance

        payload = self._maintenance_write_body()
        if payload is None:
            return
        refresh_comments = payload.get("refresh_comments", True)
        if not isinstance(refresh_comments, bool):
            self._send_json(
                {
                    "error": "bad_request",
                    "message": "refresh_comments must be a boolean",
                },
                status=400,
            )
            return

        def run():
            config = maintenance.load_config(self.server.config_path)
            return maintenance.apply_config_upgrade(
                config,
                confirm_apply=payload.get("confirm_apply") is True,
                refresh_comments=refresh_comments,
                expected_plan_id=payload.get("plan_id"),
                **self._maintenance_paths(),
            )

        self._run_maintenance_locked(run, error_code="config_upgrade_failed")

    def _run_maintenance_locked(self, run, *, error_code):
        """Run a maintenance op under the single-flight lock and serialise JSON.

        ``run()`` returns the success payload or raises ``MaintenanceError`` for
        a clean user-facing failure; any other exception becomes a 500. Every
        answer leaves after the lock is released, so a client that asks again
        as soon as it reads one is not told the operation is still busy.
        """
        from dashboard import maintenance

        if not self.server.maintenance_lock.acquire(blocking=False):
            self._send_json({"error": "maintenance_busy"}, status=429)
            return
        try:
            payload, status = run(), 200
        except maintenance.MaintenanceError as exc:
            payload, status = {"error": exc.code, "message": str(exc)}, exc.status
        except Exception as exc:  # noqa: BLE001 - surface a clean 500 to the UI
            logging.exception("dashboard_maintenance_failed code=%s", error_code)
            payload, status = {"error": error_code, "message": str(exc)}, 500
        finally:
            self.server.maintenance_lock.release()
        self._send_json(payload, status=status)

    def _maintenance_write_body(self):
        """Shared write-auth + JSON body parse for maintenance POSTs.

        Returns the parsed body dict, or ``None`` after already sending the
        appropriate error response.
        """
        body_error = self._json_body_preflight()
        if body_error:
            self._send_json(body_error[0], status=body_error[1])
            return None

        auth_error = self._require_write_auth()
        if auth_error:
            self._send_json(auth_error[0], status=auth_error[1])
            return None

        try:
            return self._read_json_body()
        except JsonBodyTooLarge as exc:
            self._send_json({"error": "request_too_large", "message": str(exc)}, status=413)
            return None
        except (JsonBodyLengthError, ValueError) as exc:
            self._send_json({"error": "bad_request", "message": str(exc)}, status=400)
            return None

    def _handle_runtime_patch(self, path):
        from ems.file_io import lock_timed_out
        from ems.runtime_commands import (
            SECTION_FIELDS,
            RuntimeWriteError,
            apply_device_update,
            apply_section_update,
            apply_system_update,
        )

        body_error = self._json_body_preflight()
        if body_error:
            self._send_json(body_error[0], status=body_error[1])
            return

        auth_error = self._require_write_auth()
        if auth_error:
            self._send_json(auth_error[0], status=auth_error[1])
            return

        try:
            payload = self._read_json_body()
            if path == "/api/runtime/system":
                result = apply_system_update(
                    self.server.runtime_state,
                    payload,
                    self.server.runtime_validation,
                    source="dashboard",
                )
            elif path[len("/api/runtime/"):] in SECTION_FIELDS:
                # Routed from the write whitelist rather than from a literal per
                # section: a section added to the whitelist without a route here
                # accepts nothing, which is how ac_charge_control shipped
                # unreachable.
                result = apply_section_update(
                    self.server.runtime_state,
                    path[len("/api/runtime/"):],
                    payload,
                    self.server.runtime_validation,
                    source="dashboard",
                )
            elif path.startswith("/api/runtime/device/"):
                browser_name = unquote(path.rsplit("/", 1)[-1])
                device_name = _resolve_external_device_name(
                    self.server, browser_name
                )
                result = apply_device_update(
                    self.server.runtime_state,
                    device_name,
                    payload,
                    self.server.runtime_validation,
                    source="dashboard",
                )
            else:
                self._send_json({"error": "not_found"}, status=404)
                return
        except RuntimeWriteError as exc:
            busy = lock_timed_out(exc)
            self._send_json(
                _external_mqtt_status_payload(
                    self.server,
                    {
                        "error": "runtime_state_busy" if busy else "invalid_runtime_update",
                        "message": f"{exc}; try again" if busy else str(exc),
                    },
                ),
                status=503 if busy else 400,
            )
            return
        except ValueError as exc:
            self._send_json(
                _external_mqtt_status_payload(
                    self.server,
                    {"error": "bad_request", "message": str(exc)},
                ),
                status=400,
            )
            return

        self._send_json(
            _external_mqtt_status_payload(
                self.server, {"updated": True, **result}
            )
        )

    def _json_body_preflight(self):
        try:
            self._json_body_length()
        except JsonBodyTooLarge as exc:
            return {"error": "request_too_large", "message": str(exc)}, 413
        except JsonBodyLengthError as exc:
            return {"error": "bad_request", "message": str(exc)}, 400
        return None

    def _json_body_length(self):
        raw_length = self.headers.get("Content-Length", "0") or "0"
        try:
            length = int(raw_length)
        except (TypeError, ValueError) as exc:
            raise JsonBodyLengthError("Content-Length must be an integer") from exc
        if length < 0:
            raise JsonBodyLengthError("Content-Length must be >= 0")
        if length > MAX_JSON_BODY_BYTES:
            raise JsonBodyTooLarge(
                f"request body exceeds {MAX_JSON_BODY_BYTES} bytes"
            )
        return length

    def _require_write_auth(self):
        if not self._auth_configured():
            return {"error": "auth_not_configured"}, 403

        if self._vouched_by_console():
            return None

        session = self._current_session()
        if session is None:
            return {"error": "not_authenticated"}, 401

        csrf_token = self.headers.get("X-CSRF-Token", "")
        if not csrf_token or not hmac_compare(csrf_token, session.csrf_token):
            return {"error": "csrf_failed"}, 403

        return None

    def _require_read_auth(self):
        # For side-effect-free GET endpoints (diagnostics, logs). A valid session
        # is required, but NOT a CSRF token: GET changes no state, SameSite=Strict
        # already blocks cross-site cookie use, and CSP frame-ancestors 'none'
        # blocks framing. This omission is deliberate, not an oversight.
        if not self._auth_configured():
            return {"error": "auth_not_configured"}, 403

        if self._vouched_by_console():
            return None

        if self._current_session() is None:
            return {"error": "not_authenticated"}, 401

        return None

    def _ui_config_payload(self):
        """The page's start-up hints: the animation choice, where the Admin console answers, and whether this address only points there."""

        console = self._named_console()
        payload = {"animation_mode": self.server.animation_mode, "admin_console": console, "console_operator": self._console_may_vouch()}
        if console is not None and not self._answered_in_full():
            payload["signpost"] = True
        return payload

    def _named_console(self):
        """The Admin console's ports, only while it keeps renewing its lease (``dashboard.console_address``) and ``dashboard.signpost`` is on."""

        if not getattr(self.server, "signpost", False):
            return None
        config_dir = getattr(self.server, "config_dir", None)
        return read_live_console(os.path.join(config_dir, CONSOLE_ADDRESS_NAME)) if config_dir else None

    def _vouched_by_console(self):
        """Whether the Admin console, the one sign-in, says its signed-in operator sent this request (``dashboard.forwarding``).

        Taken only through the local socket, where the file's permissions are
        the boundary; the key alone, which also travels to the network port,
        never stands in for a password.
        """

        key = getattr(self.server, "forwarding_key", None)
        return getattr(self.server, "local_socket", False) and vouched_by_console(self.headers, key.read() if key else None)

    def _console_may_vouch(self):
        """Whether the console's word would count for a request like this one: through the socket, with a key this EMS can read."""

        key = getattr(self.server, "forwarding_key", None)
        return bool(getattr(self.server, "local_socket", False) and sent_by_console(self.headers, key.read() if key else None))

    def _answered_in_full(self):
        """Whether the request came through the local socket or from the console itself, by its key."""

        if getattr(self.server, "local_socket", False):
            return True
        key = getattr(self.server, "forwarding_key", None)
        return sent_by_console(self.headers, key.read() if key else None)

    def _refused_by_signpost(self, path):
        """Refuse an API request on the network listener while it is a signpost to the Admin console.

        The dashboard is part of the console: while the console answers, this
        port shows the way there and gives out no data and takes no sign-in.
        Without a console, as after going back to an older one, it answers as
        it always did.
        """

        if not path.startswith("/api/") or path in SIGNPOST_OPEN_PATHS or self._answered_in_full():
            return False
        console = self._named_console()
        if console is None:
            return False
        self._send_json({"error": "moved_to_console", "admin_console": console}, status=410)
        return True

    def _current_session(self):
        return self.server.sessions.get(
            self._session_cookie_value(),
            credential=auth_file_fingerprint(self.server.auth_file),
        )

    def _session_cookie_value(self):
        raw = self.headers.get("Cookie", "")
        if not raw:
            return None
        parsed = cookies.SimpleCookie()
        try:
            parsed.load(raw)
        except cookies.CookieError:
            return None
        morsel = parsed.get(SESSION_COOKIE_NAME)
        return morsel.value if morsel else None

    def _session_cookie(self, session_id):
        parts = [
            f"{SESSION_COOKIE_NAME}={session_id}",
            "Path=/",
            "HttpOnly",
            "SameSite=Strict",
        ]
        if self.server.https_active:
            parts.append("Secure")
        return "; ".join(parts)

    def _expired_session_cookie(self):
        parts = [
            f"{SESSION_COOKIE_NAME}=",
            "Path=/",
            "Max-Age=0",
            "HttpOnly",
            "SameSite=Strict",
        ]
        if self.server.https_active:
            parts.append("Secure")
        return "; ".join(parts)

    def _send_events(self):
        remote = _request_client(self)
        if not self.server.sse_limiter.acquire(remote):
            self._send_json({"error": "sse_connection_limit"}, status=429)
            return

        self.send_response(200)
        self._send_security_headers()
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Pragma", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        last_timestamp = None
        started_at = time.monotonic()
        last_write_at = started_at

        try:
            while time.monotonic() - started_at < self.server.sse_max_connection_seconds:
                snapshot = self.server.store.latest()
                timestamp = snapshot.get("timestamp")

                message = None
                if timestamp != last_timestamp:
                    payload = json.dumps(
                        _external_mqtt_status_payload(self.server, snapshot),
                        sort_keys=True,
                    )
                    message = f"event: telemetry\ndata: {payload}\n\n"
                elif time.monotonic() - last_write_at >= SSE_HEARTBEAT_SECONDS:
                    message = ": keepalive\n\n"
                if message is not None:
                    try:
                        self.wfile.write(message.encode("utf-8"))
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        return
                    last_timestamp = timestamp
                    last_write_at = time.monotonic()

                time.sleep(1)
        finally:
            self.server.sse_limiter.release(remote)

    def _send_static(self, request_path, query=""):
        moved = modern_redirect(request_path, query)
        if moved is not None:
            self.send_response(302)
            self._send_security_headers()
            self.send_header("Location", moved)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        asset_path = modern_asset_path(request_path, SHARED_ROOT_FILES)
        asset = lookup_static_asset(STATIC_ASSETS, asset_path) if asset_path else None
        if asset is None:
            self.send_error(404)
            return

        full_path, content_type = asset
        try:
            body, etag = _static_asset_body_and_etag(full_path)
        except OSError:
            self.send_error(404)
            return

        connect = _console_sources(self) if content_type.startswith("text/html") else ()
        if _if_none_match_matches(self.headers.get("If-None-Match"), etag):
            self.send_response(304)
            self._send_security_headers(connect)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", STATIC_CACHE_CONTROL)
            self.end_headers()
            return

        self.send_response(200)
        self._send_security_headers(connect)
        self.send_header("Content-Type", content_type)
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", STATIC_CACHE_CONTROL)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


# The frontend ships unfingerprinted, so a cached copy may not be used without
# asking. Revalidation still removes the whole body from the common case, which
# is what the 359 KB per tab per reload was. Fingerprinted bundle output could
# later be served immutable instead; nothing here assumes that it is not.
STATIC_CACHE_CONTROL = "no-cache"
_STATIC_CACHE = {}
_STATIC_CACHE_LOCK = threading.Lock()


def _static_asset_body_and_etag(full_path):
    """Return the asset bytes and its validator, re-reading only when it changed."""

    stat = os.stat(full_path)
    identity = (stat.st_mtime_ns, stat.st_size)
    with _STATIC_CACHE_LOCK:
        cached = _STATIC_CACHE.get(full_path)
        if cached is not None and cached[0] == identity:
            return cached[1], cached[2]

    with open(full_path, "rb") as handle:
        body = handle.read()
    etag = '"%s"' % hashlib.sha256(body).hexdigest()[:32]

    with _STATIC_CACHE_LOCK:
        _STATIC_CACHE[full_path] = (identity, body, etag)
    return body, etag


def _if_none_match_matches(header_value, etag):
    if not header_value:
        return False
    for candidate in header_value.split(","):
        candidate = candidate.strip()
        if candidate == "*":
            return True
        if candidate.startswith("W/"):
            candidate = candidate[2:]
        if candidate == etag:
            return True
    return False


def hmac_compare(left, right):
    import hmac

    return hmac.compare_digest(str(left), str(right))


def _built_devices_only(server, payload):
    """The runtime payload with the entries of the devices this EMS controls only.

    A device switched off keeps its runtime entry (ems.runtime_devices), but
    the dashboard controls what runs; without the EMS's list, all of them.
    """

    built = getattr(server, "built_devices", None)
    if built is None or not isinstance(payload.get("devices"), dict):
        return payload
    return {**payload, "devices": {name: entry for name, entry in payload["devices"].items() if name in built}}


def _offered_device_settings(server):
    """The device settings each device has, as the EMS last saw them; none without the EMS."""

    provider = getattr(server, "device_settings", None)
    return provider() if callable(provider) else None


def start_dashboard_server(
    store,
    host="0.0.0.0",
    port=8080,
    runtime_state=None,
    auth_file=None,
    ssl_enabled=False,
    ssl_cert_file=None,
    ssl_key_file=None,
    ssl_auto_generate=True,
    base_dir=None,
    session_timeout_seconds=1800,
    session_absolute_max_seconds=43200,
    runtime_validation=None,
    config_path=None,
    runtime_state_path=None,
    log_buffer=None,
    log_redaction=False,
    animation_mode="normal",
    sse_max_connections=MAX_SSE_CONNECTIONS,
    sse_max_connections_per_ip=MAX_SSE_CONNECTIONS_PER_IP,
    sse_max_connection_seconds=SSE_MAX_CONNECTION_SECONDS,
    schedule_api=None,
    device_settings=None,
    socket_path=None,
    signpost=False,
    built_devices=None,
):
    server = DashboardHTTPServer(
        (host, int(port)),
        DashboardRequestHandler,
        store,
        runtime_state=runtime_state,
        auth_file=auth_file,
        https_active=ssl_enabled,
        session_timeout_seconds=session_timeout_seconds,
        session_absolute_max_seconds=session_absolute_max_seconds,
        runtime_validation=runtime_validation,
        config_path=config_path,
        runtime_state_path=runtime_state_path,
        log_buffer=log_buffer,
        log_redaction=log_redaction,
        animation_mode=animation_mode,
        sse_max_connections=sse_max_connections,
        sse_max_connections_per_ip=sse_max_connections_per_ip,
        sse_max_connection_seconds=sse_max_connection_seconds,
        schedule_api=schedule_api,
        device_settings=device_settings,
        signpost=signpost,
        built_devices=built_devices,
    )

    if ssl_enabled:
        from dashboard.https import ensure_dashboard_ssl_context

        context = ensure_dashboard_ssl_context(
            {
                "host": host,
                "ssl_cert_file": ssl_cert_file or os.path.join("config", "dashboard.crt"),
                "ssl_key_file": ssl_key_file or os.path.join("config", "dashboard.key"),
                "ssl_auto_generate": ssl_auto_generate,
            },
            base_dir or BASE_DIR,
        )
        server.socket = wrap_listening_socket(context, server.socket)

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    logging.info(
        "dashboard_started host=%s port=%s https=%s",
        host,
        port,
        bool(ssl_enabled),
    )
    server.socket_listener = _start_socket_listener(server, socket_path) if socket_path else None
    return server


def _start_socket_listener(network, path):
    """Answer on the local socket file too, or log why not and go on with the port alone."""

    path = os.fspath(path)
    listener = None
    try:
        _private_directory(os.path.dirname(path))
        _clear_stale_socket(path)
        listener = DashboardSocketServer(path, DashboardRequestHandler, network)
        os.chmod(path, SOCKET_MODE)
    except OSError as exc:
        if listener is not None:
            listener.server_close()
        logging.warning("dashboard_socket_unavailable path=%s error=%s", path, exc)
        return None
    threading.Thread(target=listener.serve_forever, daemon=True).start()
    logging.info("dashboard_socket_started path=%s", path)
    return listener


def _private_directory(path):
    """The socket's directory, made if missing, open to this user and its group only.

    The console hands what it forwards to whatever answers at the socket, so
    no one else may place a file there. A directory this process cannot make
    private is refused.
    """

    os.makedirs(path, mode=SOCKET_DIR_MODE, exist_ok=True)
    if os.lstat(path).st_uid == os.geteuid():
        os.chmod(path, SOCKET_DIR_MODE)
    mode = os.lstat(path).st_mode
    if not stat.S_ISDIR(mode) or mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise OSError(f"{path} is not a private directory")


def _clear_stale_socket(path):
    """Remove a socket file no server answers on any more; anything else at the path stays and fails the bind."""

    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(mode):
        return
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.settimeout(1.0)
        probe.connect(path)
    except OSError as exc:
        if exc.errno != errno.ECONNREFUSED:
            raise
        os.unlink(path)
        return
    finally:
        probe.close()
    raise OSError(f"another dashboard server answers on {path}")

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The EMS dashboard's API, forwarded from the Admin console's own address.

The Admin console serves the one browser app, the dashboard's pages as well as
its own, so the browser asks a single origin for everything. A path the EMS
answers (``dashboard.api_paths``) is passed through to the EMS's dashboard
server on this host, and its answer back:

- one sign-in, the console's. The browser holds no session of the EMS's and no
  cookie passes either way. The console answers the EMS's sign-in paths itself
  (``admin.server``), and for a request its signed-in operator sent, with its
  CSRF token for a change, it says so to the EMS (``operator``); the EMS takes
  that word only with the forwarding key and decides everything else as for any
  request.
- an allow-list of headers each way, so neither side sees what the other did
  not mean to send it; the Admin's own security headers go on every answer.
- the live stream (``/api/events``) is passed on as it arrives, not buffered.
- the client is named to the EMS (``dashboard.forwarding``), so its per-client
  limits stay per client.

The EMS is reached through its local socket file in the installation's data
directory (``ems.paths.resolve_dashboard_socket_path``), which this console
mounts as the EMS does, so no port of the host's is needed, whatever network
the console runs in. v0.11.0 cannot go back to an EMS older than the socket,
so there is no other way in: an EMS whose socket does not answer is refused.
Only the browser tests' preview server is reached at a port of this host's
loopback (``admin.test_support``). A refusal says why in its own code, so the
app can tell an EMS that is not set up from one that does not answer.
"""

import http.client
import json
import os
import socket
import threading
from dataclasses import dataclass
from pathlib import Path

from dashboard.forwarding import (
    CONSOLE_OPERATOR_HEADER,
    FORWARDED_FOR_HEADER,
    FORWARDING_KEY_HEADER,
    FORWARDING_KEY_NAME,
    ForwardingKey,
)
from dashboard.host_reach import in_bridge_network
from ems.config import normalize_dashboard_config, safe_bool
from ems.paths import UNIX_SOCKET_PATH_MAX_BYTES, dashboard_socket_path_fits, resolve_dashboard_socket_path

EMS_HOST_ENV = "EMS_ADMIN_EMS_HOST"
LOOPBACK_EMS_HOST = "127.0.0.1"
MAX_FORWARD_BODY_BYTES = 1024 * 1024
MAX_DISCARDED_BYTES = 4 * MAX_FORWARD_BODY_BYTES
CONNECT_TIMEOUT_SECONDS = 3.0
READ_TIMEOUT_SECONDS = 120.0
STREAM_TIMEOUT_SECONDS = 60.0
STREAM_PATHS = frozenset({"/api/events"})
CHUNK_BYTES = 64 * 1024

REQUEST_HEADERS = (
    "Accept",
    "Accept-Language",
    "Cache-Control",
    "Content-Type",
    "Last-Event-ID",
)
RESPONSE_HEADERS = (
    "Cache-Control",
    "Content-Disposition",
    "Content-Length",
    "Content-Type",
    "ETag",
    "Pragma",
    "Retry-After",
)


class ForwardingRefusal(Exception):
    """Why a request could not be passed to the EMS: a code and its HTTP status."""

    def __init__(self, code, status, message):
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message


def socket_path_too_long():
    """The refusal for an EMS whose socket path is longer than a socket address holds, without the path itself."""

    return ForwardingRefusal(
        "ems_socket_path_too_long",
        503,
        "The console reaches the EMS through a socket in the install directory, and that path is longer than a "
        f"socket address holds ({UNIX_SOCKET_PATH_MAX_BYTES} bytes); install EMS in a shorter directory.",
    )


@dataclass(frozen=True)
class EmsUpstream:
    """Where the EMS's dashboard server answers on this host: its socket file, or a port of the loopback for the browser tests' preview server."""

    socket: Path | None = None
    port: int | None = None


def shares_host_network():
    """Whether this Admin's ports are the host's: ``EMS_ADMIN_EMS_HOST`` names the loopback, or nothing and the Admin is not in a bridge network."""

    configured = os.environ.get(EMS_HOST_ENV, "").strip()
    if configured:
        return configured in ("127.0.0.1", "localhost", "::1")
    return not in_bridge_network()


def ems_upstream(context):
    """The installed EMS's dashboard socket, or a refusal naming why there is none.

    ``dashboard`` is read as the EMS reads it at its start: its defaults
    filled in, the switch parsed by the same helper.
    """

    if not getattr(context, "config_exists", False):
        raise ForwardingRefusal("ems_not_configured", 503, "The EMS is not set up yet.")
    try:
        config = json.loads(Path(context.config_path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        raise ForwardingRefusal("ems_config_unreadable", 503, "The EMS configuration cannot be read.")
    dashboard = normalize_dashboard_config(config.get("dashboard") if isinstance(config, dict) else None)
    if not safe_bool(dashboard.get("enabled"), False):
        raise ForwardingRefusal("ems_dashboard_disabled", 503, "The EMS dashboard is switched off.")
    return EmsUpstream(socket=resolve_dashboard_socket_path(context.data_dir))


_KEYS = {}
_KEYS_LOCK = threading.Lock()


def forwarding_key_for(context):
    """The installation's forwarding key file beside its ``config.json``, one reader per file."""

    path = os.fspath(Path(context.config_path).parent / FORWARDING_KEY_NAME)
    with _KEYS_LOCK:
        return _KEYS.setdefault(path, ForwardingKey(path))


def installed_ems():
    """The installed EMS's upstream and the forwarding key, from this host's install context."""

    from admin.install_context import detect_install_context

    context = detect_install_context()
    return ems_upstream(context), forwarding_key_for(context).ensure()


def one_line(value):
    """A header value as one line: a line break in it could start a header of its own."""

    return str(value).replace("\r", " ").replace("\n", " ")


class SocketConnection(http.client.HTTPConnection):
    """HTTP to the EMS through its local socket file."""

    def __init__(self, path, timeout):
        super().__init__("localhost", timeout=timeout)
        self._path = os.fspath(path)

    def connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            sock.connect(self._path)
        except OSError:
            sock.close()
            raise
        self.sock = sock


def _connection(upstream, timeout):
    if upstream.socket is not None:
        return SocketConnection(upstream.socket, timeout)
    return http.client.HTTPConnection(LOOPBACK_EMS_HOST, upstream.port, timeout=timeout)


def _request_target(handler):
    """The request's path and query as sent, refused unless it is printable ASCII."""

    target = handler.path
    if not target.startswith("/") or not target.isascii() or not target.isprintable() or " " in target:
        raise ForwardingRefusal("bad_request", 400, "The request path is not valid.")
    return target


def _request_body(handler):
    if handler.headers.get("Transfer-Encoding"):
        raise ForwardingRefusal("length_required", 411, "A request body needs a Content-Length.")
    raw = handler.headers.get("Content-Length")
    if raw is None:
        return None
    try:
        length = int(raw)
    except ValueError:
        raise ForwardingRefusal("bad_request", 400, "Content-Length must be an integer.")
    if length < 0:
        raise ForwardingRefusal("bad_request", 400, "Content-Length must be >= 0.")
    if length > MAX_FORWARD_BODY_BYTES:
        _discard(handler.rfile, min(length, MAX_DISCARDED_BYTES))
        raise ForwardingRefusal("request_too_large", 413, "The request body is too large.")
    return handler.rfile.read(length) if length else b""


def _discard(stream, length):
    """Read and drop up to ``length`` bytes, so the browser still reads the refusal it is sent."""

    left = length
    try:
        while left > 0:
            chunk = stream.read(min(CHUNK_BYTES, left))
            if not chunk:
                return
            left -= len(chunk)
    except OSError:
        return


def _request_headers(handler, client, key, operator):
    headers = {name: handler.headers[name] for name in REQUEST_HEADERS if handler.headers.get(name) is not None}
    if operator and key:
        headers[CONSOLE_OPERATOR_HEADER] = "1"
    headers[FORWARDED_FOR_HEADER] = client
    headers["X-Forwarded-Proto"] = "https" if getattr(handler.server, "https_active", False) else "http"
    host = handler.headers.get("Host")
    if host:
        headers["X-Forwarded-Host"] = host
    if key:
        headers[FORWARDING_KEY_HEADER] = key
    return headers


def forward(handler, upstream, *, key, security_headers, operator=False):
    """Pass the handler's request to the EMS and its answer back to the browser.

    ``operator`` says the console's signed-in operator sent it, which the
    caller decided (its session, and its CSRF token for a change); the EMS
    takes that word only with the key. Raises :class:`ForwardingRefusal`
    before anything is written to the browser; once the answer has started, a
    broken stream just ends it.
    """

    target = _request_target(handler)
    streaming = target.split("?", 1)[0] in STREAM_PATHS
    body = _request_body(handler)
    client = handler.client_address[0] if handler.client_address else "unknown"
    connection = _connection(upstream, CONNECT_TIMEOUT_SECONDS)
    try:
        try:
            connection.request(handler.command, target, body=body, headers=_request_headers(handler, client, key, operator))
            connection.sock.settimeout(STREAM_TIMEOUT_SECONDS if streaming else READ_TIMEOUT_SECONDS)
            response = connection.getresponse()
        except TimeoutError:
            raise ForwardingRefusal("ems_timeout", 504, "The EMS did not answer in time.")
        except (OSError, http.client.HTTPException):
            if upstream.socket is not None and not dashboard_socket_path_fits(upstream.socket):
                raise socket_path_too_long()
            raise ForwardingRefusal("ems_unreachable", 502, "The EMS does not answer.")
        _relay(handler, response, security_headers)
    finally:
        connection.close()


def _relay(handler, response, security_headers):
    handler.send_response(response.status, response.reason)
    for name, value in security_headers.items():
        handler.send_header(name, value)
    for name in RESPONSE_HEADERS:
        value = response.getheader(name)
        if value is not None:
            handler.send_header(name, one_line(value))
    if response.getheader("Content-Length") is None:
        handler.send_header("Connection", "close")
        handler.close_connection = True
    try:
        handler.end_headers()
    except OSError:
        handler.close_connection = True
        return
    if handler.command == "HEAD":
        return
    try:
        while True:
            chunk = response.read1(CHUNK_BYTES)
            if not chunk:
                break
            handler.wfile.write(chunk)
            handler.wfile.flush()
    except (OSError, http.client.HTTPException):
        handler.close_connection = True

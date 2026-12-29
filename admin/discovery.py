# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Local network discovery for EMS-related devices.

Discovery is manual, bounded, and probe-based: for each host in a validated
local CIDR it issues a few short-timeout HTTP GETs to known local device APIs
and classifies the JSON response, checks for a HomeWizard P1 Meter's
certificate over HTTPS, then reads the E3/DC magic word over Modbus TCP. No
daemon, no shell-out, no ping/nmap/arp, no public ranges. Concurrency
and timeouts are clamped to keep a scan cheap enough for a small Raspberry Pi.
"""

import ipaddress
import logging
import re
import socket
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

from admin.models import (
    ROLE_GRID_METER,
    ROLE_INVERTER,
    ROLE_READ_ONLY_DEVICE,
    DiscoveredDevice,
)
from ems import ahoydtu_http, apsystems_ez1, e3dc_modbus, modbus_inverters, opendtu_http, sunspec
from ems.config import (
    E3DC_MODBUS_DEFAULT_PORT,
    E3DC_MODBUS_DEFAULT_UNIT_ID,
    E3DC_MODBUS_GRID_METER_TYPE,
    HOMEWIZARD_P1_DEFAULT_PORT,
    HOMEWIZARD_P1_GRID_METER_TYPE,
    AHOYDTU_HTTP_DEFAULT_PORT,
    APSYSTEMS_EZ1_DEFAULT_PORT,
    OPENDTU_HTTP_DEFAULT_PORT,
    OPENDTU_INVERTER_SERIAL_PATTERN,
    SUNSPEC_MODBUS_GRID_METER_TYPE,
    TIBBER_PULSE_GRID_METER_TYPE,
)
from ems.homewizard import HomeWizardError, HomeWizardP1Api
from ems.mqtt_control.zendure_profiles import resolve_hardware_profile
from ems.read_only_devices import (
    AHOYDTU_HTTP_DEVICE_TYPE,
    APSYSTEMS_EZ1_DEVICE_TYPE,
    OPENDTU_HTTP_DEVICE_TYPE,
    SUNSPEC_MODBUS_DEVICE_TYPE,
)
from ems.tibber_pulse import REQUEST_TIMEOUT_SECONDS, BridgeError, TibberPulseBridge

logger = logging.getLogger("admin.discovery")

TIMEOUT_MS_MIN = 200
TIMEOUT_MS_MAX = 3000
ENDPOINT_TIMEOUT_MS_MAX = 5000
TIMEOUT_MS_DEFAULT = 600
MAX_WORKERS_MIN = 1
MAX_WORKERS_MAX = 64
MAX_WORKERS_DEFAULT = 32
# Broader than /24 would scan 512+ hosts; reject by default to stay cheap and to
# avoid sweeping ranges the operator did not clearly intend.
MAX_HOSTS = 256
DEFAULT_PORTS = (80,)
E3DC_SCAN_PORT = E3DC_MODBUS_DEFAULT_PORT
HOMEWIZARD_P1_PRODUCT_TYPE = "HWE-P1"


class CidrValidationError(ValueError):
    """Raised when a requested scan CIDR is missing, malformed, or not allowed."""


def clamp_timeout_ms(value, maximum=TIMEOUT_MS_MAX):
    return _clamp_int(value, TIMEOUT_MS_DEFAULT, TIMEOUT_MS_MIN, maximum)


def clamp_max_workers(value):
    return _clamp_int(value, MAX_WORKERS_DEFAULT, MAX_WORKERS_MIN, MAX_WORKERS_MAX)


def _clamp_int(value, default, low, high):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


# An explicit list rather than ipaddress' is_private: that also answers True
# for ::ffff:8.8.8.0/120, an IPv4-mapped range whose connections go to the
# public IPv4 hosts it names, and for documentation and benchmark ranges that
# hold no LAN device.
_SCANNABLE_NETWORKS = tuple(
    ipaddress.ip_network(value)
    for value in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "127.0.0.0/8",
        "fc00::/7",
        "fe80::/10",
        "::1/128",
    )
)


def is_scannable_address(address):
    """Whether one announced address lies in a range discovery may contact.

    mDNS answers come from anything on the LAN, and an announced address is
    otherwise contacted as given: a broker candidate gets the saved credential
    pool, a device candidate an HTTP probe.
    """

    try:
        ip = ipaddress.ip_address(str(address).strip())
    except ValueError:
        return False
    return any(ip in allowed for allowed in _SCANNABLE_NETWORKS if allowed.version == ip.version)


def validate_cidr(raw_cidr):
    """Validate a scan CIDR and return the parsed network.

    Only private, link-local, or loopback ranges are allowed, and the host count
    is capped (``MAX_HOSTS``). Public internet ranges are rejected; there is no
    unsafe override.
    """

    if not isinstance(raw_cidr, str) or not raw_cidr.strip():
        raise CidrValidationError("CIDR is required")

    try:
        network = ipaddress.ip_network(raw_cidr.strip(), strict=False)
    except ValueError as exc:
        raise CidrValidationError(f"invalid CIDR: {exc}") from exc

    if not any(network.subnet_of(allowed) for allowed in _SCANNABLE_NETWORKS
               if allowed.version == network.version):
        raise CidrValidationError(
            "only private, link-local, or loopback ranges may be scanned"
        )

    if network.num_addresses > MAX_HOSTS:
        raise CidrValidationError(
            f"range too broad: {network.num_addresses} addresses "
            f"(max {MAX_HOSTS}, i.e. no broader than /24)"
        )

    return network


def iter_scan_hosts(network):
    """Yield the host addresses to probe for a validated network.

    A single-host (/32) network has no ``hosts()`` entries, so fall back to the
    network address itself.
    """

    hosts = list(network.hosts())
    if not hosts:
        hosts = [network.network_address]
    return [str(ip) for ip in hosts]


# --- probe families ------------------------------------------------------

def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


ZENDURE_PROPERTY_KEYS = (
    "electricLevel",
    "solarInputPower",
    "outputHomePower",
    "packInputPower",
    "outputPackPower",
    "solarPower1",
    "solarPower2",
    "outputLimit",
    "smartMode",
    "acMode",
    "socLimit",
)


def probe_zendure(session, ip, timeout_s, port=80, failure_details=None):
    """Probe the Zendure local HTTP device at ``/properties/report``."""

    data = _get_json(
        session, ip, "/properties/report", timeout_s, port=port,
        failure_details=failure_details,
    )
    if not isinstance(data, dict):
        return None
    device = _zendure_inverter_candidate(data, ip, port)
    if device is None:
        _record_failure(failure_details, "Zendure API response missing expected properties")
    return device


def _zendure_inverter_candidate(data, ip, port):
    """Build an inverter candidate from a nested ``properties`` payload, or None."""

    properties = data.get("properties")
    if not isinstance(properties, dict):
        return None
    known = sum(1 for key in ZENDURE_PROPERTY_KEYS if key in properties)
    if known == 0:
        return None

    serial = _first_str(
        data.get("sn"),
        data.get("serialNumber"),
        data.get("deviceSn"),
        properties.get("sn"),
        properties.get("serialNumber"),
    )
    product = _first_str(
        data.get("product"),
        properties.get("product"),
        data.get("productName"),
        properties.get("productName"),
        data.get("productKey"),
    )
    missing = [] if serial else ["serial_number"]
    profile = resolve_hardware_profile(product) if product else None
    label = profile.display_label if profile else product
    return DiscoveredDevice(
        ip=ip,
        api_family="zendure_local_http",
        device_type=_zendure_device_type(product),
        role_suggestion=ROLE_INVERTER,
        port=port,
        display_name=f"Zendure {label}" if label else "Zendure SolarFlow device",
        model=product,
        energy_class=profile.energy_class if profile else None,
        serial_number=serial,
        confidence=0.95 if serial else 0.85,
        config_ready=bool(serial),
        missing_config_fields=missing,
    )


ZENDURE_MODEL_KEYS = (
    "product",
    "productName",
    "model",
    "modelName",
    "deviceType",
    "type",
    "productKey",
)
# Real D0 and Smart Meter 3CT samples both carry the three per-clamp apparent
# powers (all zero on a D0), so the clamp triplet is NOT reliable model evidence
# and must never be used to identify a 3CT.
ZENDURE_3CT_CLAMP_KEYS = ("a_aprt_power", "b_aprt_power", "c_aprt_power")
# Known SmartMeter 3CT model identifiers, normalized (lowercased, separators
# stripped). Matching is an explicit allowlist, never an arbitrary "3ct"
# substring, so values like "not3ct" or "device3ctcompatible" stay neutral. This
# only enriches the display label; the config always uses the generic HTTP type.
ZENDURE_3CT_MODEL_IDS = frozenset(
    {
        "smartmeter3ct",
        "zenduresmartmeter3ct",
    }
)


def _normalize_model_token(value):
    if not isinstance(value, str):
        return ""
    return re.sub(r"[^a-z0-9]+", "", value.lower())


def _zendure_model_tokens(data):
    tokens = []
    sources = [data]
    for key in ("metadata", "device", "info"):
        nested = data.get(key)
        if isinstance(nested, dict):
            sources.append(nested)
    for source in sources:
        for key in ZENDURE_MODEL_KEYS:
            token = _normalize_model_token(source.get(key))
            if token:
                tokens.append(token)
    return tokens


def _has_3ct_model_evidence(data, model_hint=None):
    tokens = list(_zendure_model_tokens(data))
    # An mDNS model hint is untrusted free text; it only counts as evidence when
    # it normalizes to an exact allowlist identifier, never via a bare substring.
    hint_token = _normalize_model_token(model_hint)
    if hint_token:
        tokens.append(hint_token)
    return any(token in ZENDURE_3CT_MODEL_IDS for token in tokens)


def _looks_like_zendure_3ct(data, model_hint=None):
    # Only an explicit model identifier identifies a 3CT. The per-clamp
    # apparent-power triplet is deliberately NOT used: a D0 exposes the same
    # fields, so it would misclassify a D0 as a 3CT.
    return _has_3ct_model_evidence(data, model_hint)


def probe_zendure_grid_meter(session, ip, timeout_s, port=80, failure_details=None):
    """Probe a Zendure grid meter serving a flat ``total_power`` at ``/properties/report``.

    The inverter probe owns payloads with a nested ``properties`` object; a grid
    meter reports a flat top-level ``total_power`` and must never be classified as
    an inverter.

    A flat numeric ``total_power`` is the functional read criterion. Both a
    Zendure D0 and a Smart Meter 3CT serve the same shape, so the device is a
    config-ready generic ``zendure_grid_meter_http`` candidate regardless of
    model. An explicit trusted model field only enriches the display label; it
    never changes the generic config type and phase fields are never used.
    """

    data = _get_json(
        session, ip, "/properties/report", timeout_s, port=port,
        failure_details=failure_details,
    )
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("properties"), dict):
        return None
    device = _zendure_grid_meter_candidate(data, ip, port)
    if device is None:
        _record_failure(
            failure_details,
            "Zendure grid meter response missing numeric total_power",
        )
    return device


def _zendure_grid_meter_candidate(data, ip, port, model_hint=None):
    """Build a grid-meter candidate from a flat ``total_power`` payload, or None.

    Numeric ``total_power`` alone makes the device config-ready via the generic
    local-HTTP grid-meter client. Explicit 3CT model evidence only adds a model
    detail to the display name; the config type stays generic either way.
    """

    if not _is_number(data.get("total_power")):
        return None

    serial = _first_str(
        data.get("deviceId"), data.get("sn"), data.get("serialNumber")
    )
    display_name = "Zendure Grid Meter via local HTTP"
    device_type = "zendure_grid_meter_http"
    if _looks_like_zendure_3ct(data, model_hint):
        display_name = "Zendure Grid Meter via local HTTP (Smart Meter 3CT)"
        device_type = "zendure_smartmeter_3ct"
    return DiscoveredDevice(
        ip=ip,
        api_family="zendure_grid_meter_http",
        device_type=device_type,
        role_suggestion=ROLE_GRID_METER,
        port=port,
        display_name=display_name,
        serial_number=serial,
        confidence=0.9,
        config_ready=True,
        missing_config_fields=[],
    )


def classify_zendure_report(data, *, ip, port, model_hint=None):
    """Classify a single ``/properties/report`` payload into a discovery candidate.

    Shared by the network scan probes and the mDNS verification path so both use
    identical inverter / grid-meter rules. A nested ``properties`` object is an
    inverter; a flat numeric ``total_power`` is a config-ready generic local-HTTP
    grid meter (an explicit model field only enriches the label). Returns
    ``None`` for anything else.
    """

    if not isinstance(data, dict):
        return None
    inverter = _zendure_inverter_candidate(data, ip, port)
    if inverter is not None:
        return inverter
    if isinstance(data.get("properties"), dict):
        return None
    return _zendure_grid_meter_candidate(data, ip, port, model_hint=model_hint)


def _zendure_device_type(product):
    """Derive a stable device_type slug from the Zendure ``product`` model.

    Falls back to the generic ``_unknown`` type when the firmware does not report
    a product (older firmware / partial payloads).
    """

    if not product:
        return "zendure_solarflow_unknown"
    slug = re.sub(r"[^a-z0-9]+", "_", product.lower()).strip("_")
    return f"zendure_{slug}" if slug else "zendure_solarflow_unknown"


def probe_shelly_gen2(session, ip, timeout_s, port=80, failure_details=None):
    """Probe the Shelly Pro / Gen2 RPC meter at ``/rpc/Shelly.GetStatus``."""

    data = _get_json(
        session, ip, "/rpc/Shelly.GetStatus", timeout_s, port=port,
        failure_details=failure_details,
    )
    if not isinstance(data, dict):
        return None

    em = data.get("em:0")
    has_em = isinstance(em, dict) and _is_number(em.get("total_act_power"))
    has_em1 = any(
        isinstance(data.get(key), dict) and _is_number(data[key].get("act_power"))
        for key in data
        if isinstance(key, str) and key.startswith("em1:")
    )
    if not (has_em or has_em1):
        _record_failure(failure_details, "Shelly API response missing expected meter properties")
        return None

    serial = _shelly_serial(data)
    return DiscoveredDevice(
        ip=ip,
        api_family="shelly_gen2",
        device_type="shelly_pro_em",
        role_suggestion=ROLE_GRID_METER,
        port=port,
        display_name="Shelly Pro / Gen2 meter",
        serial_number=serial,
        confidence=0.9,
        config_ready=True,
        missing_config_fields=[],
    )


def probe_shelly_3em_gen1(session, ip, timeout_s, port=80, failure_details=None):
    """Probe the Shelly 3EM Gen1 meter at ``/status``."""

    data = _get_json(
        session, ip, "/status", timeout_s, port=port,
        failure_details=failure_details,
    )
    if not isinstance(data, dict):
        return None

    emeters = data.get("emeters")
    has_emeters = isinstance(emeters, list) and any(
        isinstance(meter, dict) and _is_number(meter.get("power"))
        for meter in emeters
    )
    if not (has_emeters or _is_number(data.get("total_power"))):
        _record_failure(failure_details, "Shelly API response missing expected meter properties")
        return None

    serial = _first_str(data.get("mac"), _nested(data, ("device", "hostname")))
    return DiscoveredDevice(
        ip=ip,
        api_family="shelly_3em_gen1",
        device_type="shelly_3em_gen1",
        role_suggestion=ROLE_GRID_METER,
        port=port,
        display_name="Shelly 3EM (Gen1) meter",
        serial_number=serial,
        confidence=0.9,
        config_ready=True,
        missing_config_fields=[],
    )


def probe_ecotracker(session, ip, timeout_s):
    """Probe the everHome EcoTracker local REST API at ``/v1/json``."""

    data = _get_json(session, ip, "/v1/json", timeout_s)
    if not isinstance(data, dict) or not _is_number(data.get("power")):
        return None

    return DiscoveredDevice(
        ip=ip,
        api_family="ecotracker",
        device_type="ecotracker",
        role_suggestion=ROLE_GRID_METER,
        display_name="everHome EcoTracker",
        serial_number=_first_str(data.get("id"), data.get("serial")),
        confidence=0.85,
        config_ready=True,
        missing_config_fields=[],
    )


def probe_opendtu(session, ip, timeout_s, port=OPENDTU_HTTP_DEFAULT_PORT, failure_details=None):
    """Offer each inverter an OpenDTU lists at its livedata path as a read-only device.

    The OpenDTU answers without a login only while its read-only access is on,
    as the EMS needs it to read the inverter at all. An inverter whose serial
    the EMS would refuse is left out; an OpenDTU that lists none offers
    nothing.
    """

    data = _get_json(session, ip, opendtu_http.LIVEDATA_PATH, timeout_s, port=port, failure_details=failure_details)
    listed = opendtu_http.listed_inverters(data)
    if listed is None:
        if data is not None:
            _record_failure(failure_details, "OpenDTU API response lists no inverters")
        return None
    devices = tuple(
        DiscoveredDevice(
            ip=ip,
            api_family=OPENDTU_HTTP_DEVICE_TYPE,
            device_type=OPENDTU_HTTP_DEVICE_TYPE,
            role_suggestion=ROLE_READ_ONLY_DEVICE,
            port=port,
            display_name=name or "OpenDTU inverter",
            serial_number=serial,
            confidence=0.9,
            config_ready=True,
            missing_config_fields=[],
        )
        for serial, name in listed
        if OPENDTU_INVERTER_SERIAL_PATTERN.fullmatch(serial)
    )
    return devices or None


def probe_ahoydtu(session, ip, timeout_s, port=AHOYDTU_HTTP_DEFAULT_PORT, failure_details=None):
    """Offer each inverter an AhoyDTU 0.8 lists, switched on in it, as a read-only device.

    AhoyDTU lists its inverters without a login. An inverter whose serial the
    EMS would refuse is left out; an AhoyDTU that lists none offers nothing.
    """

    data = _get_json(session, ip, ahoydtu_http.LIST_PATH, timeout_s, port=port, failure_details=failure_details)
    listed = ahoydtu_http.listed_inverters(data)
    if listed is None:
        return None
    devices = tuple(
        DiscoveredDevice(
            ip=ip,
            api_family=AHOYDTU_HTTP_DEVICE_TYPE,
            device_type=AHOYDTU_HTTP_DEVICE_TYPE,
            role_suggestion=ROLE_READ_ONLY_DEVICE,
            port=port,
            display_name=name or "AhoyDTU inverter",
            serial_number=serial,
            confidence=0.9,
            config_ready=True,
            missing_config_fields=[],
        )
        for _inverter_id, serial, name in listed
        if OPENDTU_INVERTER_SERIAL_PATTERN.fullmatch(serial)
    )
    return devices or None


def probe_apsystems_ez1(session, ip, timeout_s, port=APSYSTEMS_EZ1_DEFAULT_PORT, failure_details=None):
    """Offer an APsystems EZ1 that answers its local API, Local Mode on, as a read-only device.

    The EZ1 answers only while its panels power it, so a search at night
    does not find it.
    """

    info = apsystems_ez1.device_info(_get_json(session, ip, apsystems_ez1.INFO_PATH, timeout_s, port=port, failure_details=failure_details))
    if info is None:
        return None
    serial, firmware = info
    return DiscoveredDevice(
        ip=ip,
        api_family=APSYSTEMS_EZ1_DEVICE_TYPE,
        device_type=APSYSTEMS_EZ1_DEVICE_TYPE,
        role_suggestion=ROLE_READ_ONLY_DEVICE,
        port=port,
        display_name="APsystems EZ1",
        serial_number=serial,
        firmware=firmware,
        model="EZ1",
        confidence=0.9,
        config_ready=True,
        missing_config_fields=[],
    )


HOMEWIZARD_HANDSHAKE_TIMEOUT_S = 3.0


def probe_homewizard_p1(session, ip, timeout_s, port=HOMEWIZARD_P1_DEFAULT_PORT, context=None):
    """Offer a host whose HTTPS certificate HomeWizard issued for a P1 Meter.

    ``session`` is unused: the probe is one TLS handshake, which needs neither
    the meter's token nor its pairing. The connect waits the scan's timeout, so
    a host without the port costs no more than for any other probe; the
    handshake on a port that answered may take up to
    :data:`HOMEWIZARD_HANDSHAKE_TIMEOUT_S`, since a small device's TLS
    handshake can take longer than the scan's timeout. The token is not a discovery field: the
    operator pairs the chosen meter in the hardware step, and the setup preview
    stays not ready until then.
    """

    try:
        socket.create_connection((ip, port), timeout_s).close()
    except OSError:
        return None
    api = HomeWizardP1Api(ip, port=port, timeout=max(timeout_s, HOMEWIZARD_HANDSHAKE_TIMEOUT_S), context=context)
    try:
        serial = api.identify()
    except HomeWizardError:
        return None
    finally:
        api.close()
    return DiscoveredDevice(
        ip=ip,
        api_family=HOMEWIZARD_P1_GRID_METER_TYPE,
        device_type=HOMEWIZARD_P1_GRID_METER_TYPE,
        role_suggestion=ROLE_GRID_METER,
        port=port,
        protocol="https",
        display_name="HomeWizard P1 Meter",
        serial_number=serial,
        model=HOMEWIZARD_P1_PRODUCT_TYPE,
        confidence=0.95,
        config_ready=True,
        missing_config_fields=[],
    )


# How a Tibber Pulse bridge refuses an anonymous request for its node list:
# with this text (one capture, marq24/ha-tibber-pulse-local#111), or with a
# Basic challenge naming Tibber or Homevolt (one capture, issue #341: realm
# "Access Homevolt default admin:QR-CODE", while its start page answers 200).
# Only these make a candidate: a saved bridge password is sent to nothing else.
TIBBER_BRIDGE_REFUSAL = "username/password authentication failed"
TIBBER_BRIDGE_CHALLENGE_NAMES = ("tibber", "homevolt")
TIBBER_BRIDGE_PROBE_PATH = "/nodes.json"
TIBBER_BRIDGE_READ_TIMEOUT_S = 2.5


def _is_tibber_bridge_refusal(response):
    """A 401 carrying the bridge's refusal text or a challenge naming Tibber or Homevolt.

    Only the first 2 KiB of a 401 are read; any other answer is not read at all.
    """
    if response.status_code != 401:
        return False
    challenge = str(response.headers.get("WWW-Authenticate") or "").lower()
    head = next(response.iter_content(2048), b"")
    body = head.decode("utf-8", "replace").lower() if isinstance(head, bytes) else str(head).lower()
    named = challenge.startswith("basic") and any(name in challenge for name in TIBBER_BRIDGE_CHALLENGE_NAMES)
    return TIBBER_BRIDGE_REFUSAL in body or named


def probe_tibber_bridge(session, ip, timeout_s):
    """A Tibber Pulse bridge that refuses an anonymous request for its node list."""

    # A dead host fails at the connect timeout; a bridge that accepted the
    # connection often needs more than a second to answer.
    response = session.get(
        f"http://{ip}{TIBBER_BRIDGE_PROBE_PATH}",
        timeout=(timeout_s, max(timeout_s, TIBBER_BRIDGE_READ_TIMEOUT_S)),
        allow_redirects=False,
        stream=True,
    )
    try:
        if not _is_tibber_bridge_refusal(response):
            return None
    finally:
        response.close()
    return DiscoveredDevice(
        ip=ip,
        api_family=TIBBER_PULSE_GRID_METER_TYPE,
        device_type=TIBBER_PULSE_GRID_METER_TYPE,
        role_suggestion=ROLE_GRID_METER,
        display_name="Tibber Pulse bridge",
        confidence=0.6,
        config_ready=False,
        missing_config_fields=["grid_meter.credentials_ref"],
        verified=False,
    )


def unlock_tibber_bridge(session, device, passwords, timeout=None):
    """Try the saved bridge passwords on a found bridge, and only on one.

    ``passwords`` yields ``(credentials_ref, password)``. The first password
    the bridge accepts names the grid meter's ``credentials_ref``; its node list
    gives the reading head. The head's EUI is not the bridge's serial, so the
    found device stays keyed by its address across scans. A bridge no saved password opens stays a candidate
    that still needs one. Only a 200 proves the bridge took the password: one
    whose node list is no JSON keeps the password and still needs its node. A
    server error ends the attempt, since the bridge answers a wrong login with
    401 and hangs under load; any other answer, a 404 among them, tries the next
    password. The requests go through the EMS's own bridge reader.
    """

    if device.api_family != TIBBER_PULSE_GRID_METER_TYPE:
        return device
    for ref, password in passwords:
        bridge = TibberPulseBridge(device.ip, password, session=session, timeout=timeout or REQUEST_TIMEOUT_SECONDS)
        try:
            nodes = bridge.read_json("/nodes.json")
        except BridgeError as exc:
            if exc.status is not None and exc.status >= 500:
                return device
            if exc.reason != "bad_json":
                continue
            nodes = []
        except requests.RequestException:
            return device
        nodes = [
            node for node in (nodes if isinstance(nodes, list) else [])
            if isinstance(node, dict) and str(node.get("node_id", "")).isdecimal()
            and 1 <= int(node["node_id"]) <= 255
        ]
        device.credentials_ref = ref
        device.verified = True
        device.firmware = _bridge_firmware(bridge)
        if nodes:
            first = min(nodes, key=lambda node: int(node["node_id"]))
            device.node_id = int(first["node_id"])
            device.config_ready = True
            device.missing_config_fields = []
            device.confidence = 0.95
        else:
            device.missing_config_fields = ["grid_meter.node_id"]
        return device
    return device


def _bridge_firmware(bridge):
    try:
        data = bridge.read_json("/test.json")
    except (BridgeError, requests.RequestException):
        return None
    return _first_str(data.get("esp32_fw_v")) if isinstance(data, dict) else None


def probe_e3dc_modbus(session, ip, timeout_s, port=None):
    """Read the E3/DC magic word over Modbus TCP; only ``0xE3DC`` is a candidate.

    ``session`` is unused: the probe shares the HTTP probes' signature, not
    their transport. One connect per host, and the detection stops at the
    first transport error, so a closed port or a silent service costs at most
    one timeout. It probes the config default port and unit ID; the candidate
    carries the port, and a system set to another unit ID is entered by hand.
    """

    client = e3dc_modbus.ReadOnlyModbusTcpClient(
        ip, E3DC_SCAN_PORT if port is None else port, unit_id=E3DC_MODBUS_DEFAULT_UNIT_ID, timeout=timeout_s
    )
    try:
        client.connect()
        mapping = e3dc_modbus.detect_magic_mapping(client, E3DC_MODBUS_DEFAULT_UNIT_ID, f"{ip}:{client.port}")
        try:
            info = e3dc_modbus.read_identification(client, mapping)
        except e3dc_modbus.ModbusError:
            info = {}
    except (e3dc_modbus.ModbusError, OSError, ValueError):
        return None
    finally:
        client.close()
    model = _first_str(info.get("model"))
    return DiscoveredDevice(
        ip=ip,
        api_family=E3DC_MODBUS_GRID_METER_TYPE,
        device_type=E3DC_MODBUS_GRID_METER_TYPE,
        role_suggestion=ROLE_GRID_METER,
        port=client.port,
        protocol="modbus_tcp",
        display_name=f"E3/DC {model}" if model else "E3/DC storage system",
        serial_number=_first_str(info.get("serial_number")),
        firmware=_first_str(info.get("firmware_release")),
        model=model,
        confidence=0.95,
        config_ready=True,
        missing_config_fields=[],
    )


SUNSPEC_SCAN_PORT = 502
SUNSPEC_SCAN_UNIT_IDS = (1, 200, 71)
SUNSPEC_SMA_UNIT_IDS = (126,)
SUNSPEC_ALTERNATE_PORT = 1502
SUNSPEC_ALTERNATE_UNIT_IDS = (1, 71)
SUNSPEC_SCAN = {
    SUNSPEC_SCAN_PORT: (SUNSPEC_SCAN_UNIT_IDS, SUNSPEC_SMA_UNIT_IDS),
    SUNSPEC_ALTERNATE_PORT: (SUNSPEC_ALTERNATE_UNIT_IDS,),
}
SUNSPEC_INVERTER_FIND = "sunspec_inverter"


def _sunspec_units(client, unit_ids):
    """``(unit_id, models, common)`` of each unit that serves a meter or an inverter model.

    A unit that answers with a Modbus exception or without either model is
    skipped, and so is one that serves the very chain and common model a unit
    before it served: a device that answers every unit ID alike is one device.
    The walk stops at the first unit that serves a meter, and at a transport
    error, a unit that stays silent among them, keeping what it found before.
    """

    found = []
    for unit_id in unit_ids:
        client.unit_id = unit_id
        try:
            models = sunspec.chain_models(client)
        except (sunspec.SunSpecError, e3dc_modbus.ModbusExceptionResponse):
            continue
        except (e3dc_modbus.ModbusError, OSError, ValueError):
            break
        if not (sunspec.serves_meter(models) or sunspec.serves_inverter(models)):
            continue
        try:
            common = sunspec.read_common(client)
        except (sunspec.SunSpecError, e3dc_modbus.ModbusExceptionResponse):
            common = ("", "", "")
        except (e3dc_modbus.ModbusError, OSError, ValueError):
            break
        if any(models == seen_models and common == seen_common for _unit, seen_models, seen_common in found):
            continue
        found.append((unit_id, models, common))
        if sunspec.serves_meter(models):
            break
    return found


def _sunspec_finds(ip, port, models_found):
    finds = []
    for unit_id, models, (manufacturer, model, serial) in models_found:
        name = " ".join(part for part in (manufacturer, model) if part)
        if sunspec.serves_inverter(models):
            inverter_id = next(model_id for model_id, _a, _l in models if model_id in sunspec.INT_INVERTER_MODELS | sunspec.FLOAT_INVERTER_MODELS)
            finds.append(
                DiscoveredDevice(
                    ip=ip,
                    api_family=SUNSPEC_MODBUS_DEVICE_TYPE,
                    device_type=SUNSPEC_INVERTER_FIND,
                    role_suggestion=ROLE_READ_ONLY_DEVICE,
                    port=port,
                    protocol="modbus_tcp",
                    display_name=name or "SunSpec inverter",
                    model=model or f"SunSpec model {inverter_id}",
                    confidence=0.85,
                    config_ready=True,
                    missing_config_fields=[],
                    unit_id=unit_id,
                )
            )
        if sunspec.serves_meter(models):
            meter_id = next(model_id for model_id, _a, _l in models if model_id in sunspec.INT_METER_MODELS | sunspec.FLOAT_METER_MODELS)
            finds.append(
                DiscoveredDevice(
                    ip=ip,
                    api_family=SUNSPEC_MODBUS_GRID_METER_TYPE,
                    device_type=SUNSPEC_MODBUS_GRID_METER_TYPE,
                    role_suggestion=ROLE_GRID_METER,
                    port=port,
                    protocol="modbus_tcp",
                    display_name=name or "SunSpec meter",
                    serial_number=_first_str(serial),
                    model=model or f"SunSpec model {meter_id}",
                    confidence=0.85,
                    config_ready=True,
                    missing_config_fields=[],
                    unit_id=unit_id,
                )
            )
    return finds


def _probe_sunspec_port(ip, timeout_s, port, unit_ids):
    """The finds of ``unit_ids`` on one connection; ``None`` when the port takes no connection."""

    client = e3dc_modbus.ReadOnlyModbusTcpClient(ip, port, unit_id=unit_ids[0], timeout=timeout_s)
    try:
        client.connect()
    except (e3dc_modbus.ModbusError, OSError, ValueError):
        client.close()
        return None
    try:
        found = _sunspec_units(client, unit_ids)
    except (e3dc_modbus.ModbusError, OSError, ValueError):
        return []
    finally:
        client.close()
    return _sunspec_finds(ip, port, found)


def probe_sunspec_modbus(session, ip, timeout_s, port=None):
    """Offer what a device serves as SunSpec models over Modbus TCP: its meter, its inverter, or both.

    ``session`` is unused. Without a ``port`` it tries 502 and, when that finds
    nothing, 1502, where SolarEdge and KOSTAL inverters often answer. One
    connection per group of unit IDs tries the units these devices are commonly
    served at: on 502 1, 200 (a Fronius inverter's primary meter) and 71 (a
    Kostal Smart Energy Meter), then, when they serve nothing, 126 on a
    connection of its own, where an SMA inverter serves SunSpec and may leave
    the others unanswered; on 1502 1 and 71 (a KOSTAL Plenticore). A unit with
    a meter model is offered as a grid meter, the first one only, and the walk
    stops there; each unit with an inverter model before it, or at it, as a
    read-only device. A transport error, a unit that stays silent, ends the
    walk of its group; a port that takes no connection is not asked again, so a
    closed port costs one timeout. Only reads are sent.
    Each candidate carries its unit ID; one find is returned as it is, several
    as a tuple.
    """

    ports = (port,) if port is not None else (SUNSPEC_SCAN_PORT, SUNSPEC_ALTERNATE_PORT)
    for candidate_port in ports:
        for unit_ids in SUNSPEC_SCAN.get(candidate_port, SUNSPEC_SCAN[SUNSPEC_SCAN_PORT]):
            finds = _probe_sunspec_port(ip, timeout_s, candidate_port, unit_ids)
            if finds is None:
                break
            if finds:
                return finds[0] if len(finds) == 1 else tuple(finds)
    return None


_modbus_unanswered = threading.local()


def _modbus_probe_client(ip, port, unit_id, timeout_s):
    """A connected read-only client for a maker's Modbus probe, or None when the port takes no connection.

    Within one run of the probes against a host (``probe_host``), a port that
    took none is not asked again by the probes after it, so a firewall that
    drops the connection silently costs one timeout, not one per maker; the
    next run asks it anew.
    """

    key = (ip, port)
    unanswered = getattr(_modbus_unanswered, "ports", None)
    if unanswered is not None and key in unanswered:
        return None
    client = e3dc_modbus.ReadOnlyModbusTcpClient(ip, port, unit_id=unit_id, timeout=timeout_s)
    try:
        client.connect()
    except (e3dc_modbus.ModbusError, OSError, ValueError):
        client.close()
        if unanswered is not None:
            unanswered.add(key)
        return None
    return client


def probe_huawei_modbus(session, ip, timeout_s, port=None):
    """Offer a Huawei SUN2000 that names itself at register 30000 as a read-only device.

    ``session`` is unused. One connection to port 502 reads unit ID 1, as an
    SDongle serves the inverter; a model name that does not start with
    ``SUN2000`` is no candidate. Only reads are sent. An SDongle that needs a
    moment after the connection before it answers may not be found within
    the scan's timeout and is added by hand.
    """

    kind = modbus_inverters.HUAWEI_SUN2000
    port = kind.default_port if port is None else port
    client = _modbus_probe_client(ip, port, kind.default_unit_id, timeout_s)
    if client is None:
        return None
    try:
        model = modbus_inverters.huawei_model(client)
        if not model.upper().startswith("SUN2000"):
            return None
        serial = modbus_inverters.huawei_serial(client)
    except (e3dc_modbus.ModbusError, OSError, ValueError):
        return None
    finally:
        client.close()
    return DiscoveredDevice(
        ip=ip,
        api_family=kind.device_type,
        device_type=kind.device_type,
        role_suggestion=ROLE_READ_ONLY_DEVICE,
        port=port,
        protocol="modbus_tcp",
        display_name=f"Huawei {model}",
        model=model,
        serial_number=serial or None,
        confidence=0.9,
        config_ready=True,
        missing_config_fields=[],
        unit_id=kind.default_unit_id,
    )


def probe_marstek(session, ip, timeout_s, port=None):
    """Offer a Marstek Venus that answers ``Marstek.GetDevice`` on its Local API port as a battery to add.

    ``session`` is unused. One UDP request to port 30000, nothing else; the
    battery is added to be read, and is controlled only when its entry and
    the Marstek write gate say so.
    """

    from ems import marstek

    port = marstek.DEFAULT_PORT if port is None else port
    found = marstek.identify(ip, port, timeout=min(float(timeout_s), 1.0))
    if found is None:
        return None
    model, mac = found
    return DiscoveredDevice(
        ip=ip,
        api_family=marstek.MARSTEK_DEVICE_TYPE,
        device_type=marstek.MARSTEK_DEVICE_TYPE,
        role_suggestion=ROLE_READ_ONLY_DEVICE,
        port=port,
        protocol="marstek_local_api",
        display_name=f"Marstek {model}",
        model=model,
        serial_number=mac,
        confidence=0.9,
        config_ready=True,
        missing_config_fields=[],
    )


def probe_anker(session, ip, timeout_s, port=None):
    """Offer an Anker SOLIX battery whose serial number at input register 10100 names a model the EMS knows as a battery to add.

    ``session`` is unused. One connection to port 502 at unit ID 1 reads the
    serial number with the read-only client; its product code names the
    model, and any other device is no candidate. The battery is added to be
    read, and is controlled only when its entry and the Anker write gate say so.
    """

    from ems import anker

    port = anker.DEFAULT_PORT if port is None else port
    client = _modbus_probe_client(ip, port, anker.DEFAULT_UNIT_ID, timeout_s)
    if client is None:
        return None
    try:
        found = anker.read_identity(client)
    except (e3dc_modbus.ModbusError, OSError, ValueError):
        return None
    finally:
        client.close()
    if found is None:
        return None
    model, serial = found
    return DiscoveredDevice(
        ip=ip,
        api_family=anker.ANKER_DEVICE_TYPE,
        device_type=anker.ANKER_DEVICE_TYPE,
        role_suggestion=ROLE_READ_ONLY_DEVICE,
        port=port,
        protocol="modbus_tcp",
        display_name=f"Anker SOLIX {model}",
        model=model,
        serial_number=serial,
        confidence=0.9,
        config_ready=True,
        missing_config_fields=[],
    )


def probe_sungrow_modbus(session, ip, timeout_s, port=None):
    """Offer a Sungrow that answers its device type code and serial at unit ID 1 as a read-only device.

    ``session`` is unused. One connection to port 502 reads input register
    5000 (a code Sungrow lists for an SG or an SH) and the serial at 4990
    (printable); anything else is no candidate. Only reads are sent.
    """

    kind = modbus_inverters.SUNGROW
    port = kind.default_port if port is None else port
    client = _modbus_probe_client(ip, port, kind.default_unit_id, timeout_s)
    if client is None:
        return None
    try:
        identity = modbus_inverters.sungrow_identity(client)
    except (e3dc_modbus.ModbusError, OSError, ValueError):
        return None
    finally:
        client.close()
    if identity is None:
        return None
    hybrid, serial = identity
    model = "SH" if hybrid else "SG"
    return DiscoveredDevice(
        ip=ip,
        api_family=kind.device_type,
        device_type=kind.device_type,
        role_suggestion=ROLE_READ_ONLY_DEVICE,
        port=port,
        protocol="modbus_tcp",
        display_name=f"Sungrow {model}",
        model=model,
        serial_number=serial,
        confidence=0.85,
        config_ready=True,
        missing_config_fields=[],
        unit_id=kind.default_unit_id,
    )


def probe_victron_modbus(session, ip, timeout_s, port=None):
    """Offer a Victron GX whose system service names its serial at unit ID 100 as a read-only device.

    ``session`` is unused. One connection to port 502 reads holding register
    800 at unit ID 100 (the serial, letters and digits); anything else is no
    candidate. Modbus TCP must be switched on in the GX. Only reads are sent.
    """

    kind = modbus_inverters.VICTRON_GX
    port = kind.default_port if port is None else port
    client = _modbus_probe_client(ip, port, kind.default_unit_id, timeout_s)
    if client is None:
        return None
    try:
        serial = modbus_inverters.victron_serial(client)
    except (e3dc_modbus.ModbusError, OSError, ValueError):
        return None
    finally:
        client.close()
    if serial is None:
        return None
    return DiscoveredDevice(
        ip=ip,
        api_family=kind.device_type,
        device_type=kind.device_type,
        role_suggestion=ROLE_READ_ONLY_DEVICE,
        port=port,
        protocol="modbus_tcp",
        display_name="Victron GX",
        model="GX",
        serial_number=serial,
        confidence=0.85,
        config_ready=True,
        missing_config_fields=[],
        unit_id=kind.default_unit_id,
    )


PROBES = (
    probe_zendure,
    probe_zendure_grid_meter,
    probe_shelly_gen2,
    probe_shelly_3em_gen1,
    probe_ecotracker,
    probe_opendtu,
    probe_ahoydtu,
    probe_apsystems_ez1,
    probe_homewizard_p1,
    probe_tibber_bridge,
    probe_marstek,
    probe_anker,
    probe_e3dc_modbus,
    probe_sunspec_modbus,
    probe_huawei_modbus,
    probe_sungrow_modbus,
    probe_victron_modbus,
)


def verify_zendure_endpoint(ip, port=80, timeout_ms=TIMEOUT_MS_DEFAULT, session=None,
                            failure_details=None, model_hint=None):
    """HTTP-verify a single Zendure host:port (used by mDNS discovery).

    Requests ``/properties/report`` once and runs it through the shared
    classifier, so an mDNS-advertised inverter, Smart Meter 3CT, or neutral grid
    meter is promoted through the same rules the network scan uses. Returns a
    ``DiscoveredDevice`` on success or ``None`` on any failure. ``model_hint`` is
    untrusted mDNS metadata; it can only confirm a 3CT via the strict allowlist.
    """

    timeout_s = clamp_timeout_ms(timeout_ms, ENDPOINT_TIMEOUT_MS_MAX) / 1000.0
    owns_session = session is None
    session = session or requests.Session()
    try:
        data = _get_json(
            session, ip, "/properties/report", timeout_s, port=port,
            failure_details=failure_details,
        )
        if not isinstance(data, dict):
            return None
        device = classify_zendure_report(
            data, ip=ip, port=port, model_hint=model_hint
        )
        if device is None:
            _record_failure(
                failure_details,
                "Zendure API response is not a supported inverter or grid meter",
            )
        return device
    except requests.RequestException as exc:
        _record_failure(failure_details, _request_failure_reason(exc, timeout_s))
        return None
    except ValueError:
        _record_failure(failure_details, "Invalid JSON from /properties/report")
        return None
    finally:
        if owns_session:
            session.close()


def verify_shelly_meter_endpoint(ip, port=80, timeout_ms=TIMEOUT_MS_DEFAULT,
                                 session=None, failure_details=None):
    """HTTP-verify a supported Shelly grid meter advertised through mDNS."""

    timeout_s = clamp_timeout_ms(timeout_ms, ENDPOINT_TIMEOUT_MS_MAX) / 1000.0
    owns_session = session is None
    session = session or requests.Session()
    try:
        for probe in (probe_shelly_gen2, probe_shelly_3em_gen1):
            try:
                device = probe(
                    session, ip, timeout_s, port=port,
                    failure_details=failure_details,
                )
            except requests.RequestException as exc:
                _record_failure(
                    failure_details, _request_failure_reason(exc, timeout_s)
                )
                continue
            except ValueError:
                _record_failure(failure_details, "Invalid JSON from Shelly API")
                continue
            if device is not None:
                return device
        return None
    finally:
        if owns_session:
            session.close()


def probe_host(session, ip, timeout_s):
    """Run every probe family against one host; return the first match or None.

    A match is one device, or a tuple of the devices one host offers, as an
    OpenDTU offers each inverter it reads.
    """

    _modbus_unanswered.ports = set()
    try:
        for probe in PROBES:
            try:
                device = probe(session, ip, timeout_s)
            except requests.RequestException:
                # Unreachable/timeout/refused hosts are the common case in a sweep;
                # never let one host fail the whole scan.
                continue
            except ValueError:
                continue
            if device is not None:
                return device
        return None
    finally:
        _modbus_unanswered.ports = None


class _SavedBridgePasswords:
    """The saved bridge passwords, read once and only when a bridge is found."""

    def __init__(self, provider):
        self._provider = provider
        self._lock = threading.Lock()
        self._passwords = None

    def get(self):
        with self._lock:
            if self._passwords is None:
                try:
                    self._passwords = list(self._provider()) if self._provider else []
                except Exception as exc:
                    logger.warning("saved bridge passwords unreadable: %s", type(exc).__name__)
                    self._passwords = []
            return self._passwords


def scan_network(cidr, timeout_ms=TIMEOUT_MS_DEFAULT, max_workers=MAX_WORKERS_DEFAULT,
                 session=None, progress_callback=None, bridge_passwords=None):
    """Scan a validated CIDR and return ``(devices, errors)``.

    Runs bounded-parallel HTTP probes with a shared session, plus the Modbus
    TCP probe for an E3/DC. Partial results are
    returned even when most hosts are unreachable. Raises ``CidrValidationError``
    on an invalid or disallowed CIDR before any network traffic.

    When ``progress_callback`` is given it is invoked after each host result with
    the running counts, so a caller can surface granular per-host progress.
    """

    network = validate_cidr(cidr)
    timeout_s = clamp_timeout_ms(timeout_ms) / 1000.0
    workers = clamp_max_workers(max_workers)
    hosts = iter_scan_hosts(network)

    owns_session = session is None
    session = session or requests.Session()
    devices = []
    errors = []
    checked = 0
    saved = _SavedBridgePasswords(bridge_passwords)

    def probe_and_unlock(ip):
        found = probe_host(session, ip, timeout_s)
        if isinstance(found, tuple):
            return found
        if found is not None and found.api_family == TIBBER_PULSE_GRID_METER_TYPE:
            found = unlock_tibber_bridge(
                session, found, saved.get(), (timeout_s, max(timeout_s, TIBBER_BRIDGE_READ_TIMEOUT_S))
            )
        return () if found is None else (found,)

    try:
        with ThreadPoolExecutor(max_workers=min(workers, len(hosts))) as pool:
            futures = {pool.submit(probe_and_unlock, ip): ip for ip in hosts}
            for future in as_completed(futures):
                ip = futures[future]
                try:
                    found = future.result()
                except Exception as exc:  # defensive: keep the scan alive
                    errors.append({"ip": ip, "error": str(exc)})
                else:
                    devices.extend(found)
                checked += 1
                if progress_callback is not None:
                    progress_callback({
                        "total_hosts": len(hosts),
                        "checked_hosts": checked,
                        "found_devices": len(devices),
                        "failed_hosts": len(errors),
                        "current_ip": ip,
                    })
    finally:
        if owns_session:
            session.close()

    devices.sort(key=lambda d: tuple(int(part) for part in d.ip.split(".")) if
                 d.ip.count(".") == 3 else (0,))
    return devices, errors


# --- low level HTTP helpers ---------------------------------------------

def _get_json(session, ip, path, timeout_s, port=80, failure_details=None):
    host = ip if port == 80 else f"{ip}:{port}"
    response = session.get(
        f"http://{host}{path}",
        timeout=timeout_s,
        headers={"Accept": "application/json"},
    )
    if response.status_code != 200:
        _record_failure(
            failure_details, f"HTTP {response.status_code} from {path}"
        )
        return None
    try:
        return response.json()
    except ValueError:
        _record_failure(failure_details, f"Invalid JSON from {path}")
        return None


def _record_failure(failure_details, reason):
    if failure_details is not None:
        failure_details.append(reason)


def _request_failure_reason(exc, timeout_s):
    if isinstance(exc, requests.Timeout):
        return f"HTTP verification timeout after {timeout_s:g}s"
    text = str(exc)
    if isinstance(exc, requests.ConnectionError) and "refused" in text.lower():
        return "HTTP connection refused"
    if isinstance(exc, requests.ConnectionError):
        return f"HTTP connection failed: {text}"
    return f"HTTP verification failed: {text}"


def _first_str(*values):
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _nested(data, path):
    current = data
    for part in path:
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _shelly_serial(data):
    sys_info = data.get("sys")
    if isinstance(sys_info, dict):
        return _first_str(sys_info.get("mac"), sys_info.get("id"))
    return None

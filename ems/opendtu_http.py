# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Inverters an OpenDTU reads, taken from its local web API and never controlled.

``GET /api/livedata/status?inv=<serial>`` answers one inverter in one request:
whether the OpenDTU reaches it, how old its last answer is (``data_age``,
seconds), its limit and the power of each AC and DC channel. Each inverter is
read every ``POLL_SECONDS`` on a thread of its own, and one that does not
answer backs off; the control loop only takes the last result. Only ``GET`` is
ever sent: setting the limit (``POST /api/limit/config``) belongs to a write
path of its own.
"""

import time

import requests

from ems.http_inverter import (
    HttpInverterReader,
    HttpInverterRuntime,
    InverterAnswerError,
    InverterReading,
    build_http_inverter_runtime,
    plausible_power,
)

LIVEDATA_PATH = "/api/livedata/status"


class OpenDtuAnswerError(InverterAnswerError):
    """The OpenDTU answered, but not with a reading of the configured inverter."""


def _channel_power(channels, key):
    channel = channels.get(key) if isinstance(channels, dict) else None
    power = channel.get("Power") if isinstance(channel, dict) else None
    return plausible_power(power.get("v")) if isinstance(power, dict) else None


def _channel_keys(channels):
    if not isinstance(channels, dict):
        return []
    return sorted((key for key in channels if str(key).isdigit()), key=int)


def select_inverter(payload, serial):
    """The inverter ``serial`` names in a livedata answer, or the only one when no serial is set."""

    inverters = payload.get("inverters") if isinstance(payload, dict) else None
    if not isinstance(inverters, list):
        raise OpenDtuAnswerError("the answer lists no inverters")
    listed = [item for item in inverters if isinstance(item, dict)]
    if serial is None:
        if len(listed) != 1:
            raise OpenDtuAnswerError(f"the OpenDTU lists {len(listed)} inverters; set serial to choose one")
        return listed[0]
    wanted = str(serial).strip().lower()
    for item in listed:
        if str(item.get("serial") or "").strip().lower() == wanted:
            return item
    raise OpenDtuAnswerError(f"the OpenDTU lists no inverter {serial}")


def listed_inverters(payload):
    """``(serial, name)`` of each inverter a livedata answer lists, or ``None`` for an answer no OpenDTU gives.

    The answer without ``inv`` lists every inverter beside the OpenDTU's own
    ``total``; the two together tell an OpenDTU's answer apart. An entry
    without a serial names no inverter and is left out.
    """

    if not isinstance(payload, dict):
        return None
    total = payload.get("total")
    inverters = payload.get("inverters")
    if not isinstance(total, dict) or "Power" not in total or not isinstance(inverters, list):
        return None
    listed = []
    for item in inverters:
        serial = item.get("serial") if isinstance(item, dict) else None
        if isinstance(serial, bool) or not isinstance(serial, (str, int)) or not str(serial).strip():
            continue
        name = item.get("name")
        listed.append((str(serial).strip(), name.strip() if isinstance(name, str) else ""))
    return tuple(listed)


def parse_inverter(item):
    """Map one inverter of a livedata answer onto a reading.

    A summary without channels, as the OpenDTU lists inverters when no
    ``inv`` is asked for, is no reading: its power is unknown, not 0.
    """

    output_w = _channel_power(item.get("AC"), "0")
    if output_w is None:
        raise OpenDtuAnswerError("the answer carries no AC power for the inverter")
    dc = item.get("DC")
    pv_inputs = [_channel_power(dc, key) for key in _channel_keys(dc)]
    age = item.get("data_age")
    limit = plausible_power(item.get("limit_absolute"))
    return InverterReading(
        serial=str(item.get("serial") or ""),
        reachable=item.get("reachable") is True,
        data_age_seconds=float(age) if plausible_power(age) is not None and age >= 0 else None,
        output_w=output_w,
        pv_inputs_w=tuple(pv_inputs),
        limit_w=limit if limit is not None and limit >= 0 else None,
    )



class OpenDtuDevice(HttpInverterReader):
    """One configured inverter, read through its OpenDTU's web API on a thread of its own."""

    EVENT = "opendtu_http"
    LABEL = "the OpenDTU"

    def __init__(self, settings, *, session=None, clock=time.monotonic):
        super().__init__(settings, session=session, clock=clock)
        self.configured_serial = settings["serial"]
        self._serial = self.configured_serial

    @property
    def url(self):
        return f"{self.base_url}{LIVEDATA_PATH}"

    def _refused(self, response):
        if response.status_code == 401:
            raise OpenDtuAnswerError("the OpenDTU refuses to be read; allow read-only access in its security settings")

    def _get(self, params):
        return self._get_json(LIVEDATA_PATH, params)

    def _forget(self):
        if self.configured_serial is None:
            self._serial = None

    def _read(self):
        """One inverter's channels; without a configured serial, the only inverter's.

        The list without ``inv`` carries no channels on current firmware, so the
        serial it names is asked for once and kept until a read fails.
        """

        if self._serial is None:
            listed = select_inverter(self._get(None), None)
            if isinstance(listed.get("AC"), dict):
                return parse_inverter(listed)
            serial = str(listed.get("serial") or "").strip()
            if not serial:
                raise OpenDtuAnswerError("the OpenDTU names no serial for its inverter")
            self._serial = serial
        return parse_inverter(select_inverter(self._get({"inv": self._serial}), self._serial))


class OpenDtuDeviceRuntime(HttpInverterRuntime):
    """The ``opendtu_http`` entries of ``devices[]``, each read on a thread of its own."""


def build_opendtu_device_runtime(device_configs, *, session_factory=requests.Session):
    """Build the runtime for the enabled OpenDTU entries, or ``None`` if there are none."""

    from ems.config import opendtu_http_device_settings
    from ems.read_only_devices import OPENDTU_HTTP_DEVICE_TYPE

    return build_http_inverter_runtime(
        device_configs,
        kind=OPENDTU_HTTP_DEVICE_TYPE,
        settings=opendtu_http_device_settings,
        reader=OpenDtuDevice,
        runtime=OpenDtuDeviceRuntime,
        session_factory=session_factory,
    )

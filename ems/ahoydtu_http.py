# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Inverters an AhoyDTU reads, taken from its local web API and never controlled.

AhoyDTU 0.8 answers three ``GET`` requests this module asks, none of which
needs its password:

- ``/api/inverter/list`` lists each inverter with its position (``id``), its
  serial and whether it is switched on (``enabled``);
- ``/api/index`` carries the DTU's clock (``generic.ts_now``, Unix seconds)
  and, per inverter, whether it answers (``is_avail``) and when it last did
  (``ts_last_success``);
- ``/api/inverter/id/<id>`` carries the inverter's channels: ``ch[0]`` its AC
  fields, ``ch[1]`` onwards each PV input's DC fields, the power third in
  both (``P_AC``, ``P_DC``), and its limit as a share of its maximum
  (``power_limit_read`` in %, ``max_pwr`` in W).

Every other path, among them ones that restart or reset the DTU on a ``GET``,
is never asked. AhoyDTU 0.9 answers in another shape and has no
``/api/index``; it is refused with a message that says so rather than misread.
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

LIST_PATH = "/api/inverter/list"
INDEX_PATH = "/api/index"
INVERTER_PATH = "/api/inverter/id/{id}"
POWER_FIELD = 2
UNSUPPORTED_ANSWER = "the AhoyDTU does not answer as AhoyDTU 0.8 does; EMS reads AhoyDTU 0.8, not 0.9 or later yet"


class AhoyDtuAnswerError(InverterAnswerError):
    """The AhoyDTU answered, but not with a reading of the configured inverter."""


def _inverter_id(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def listed_inverters(payload):
    """``(id, serial, name)`` of each enabled inverter an inverter list names, or ``None`` for an answer no AhoyDTU 0.8 gives.

    The list carries its inverters beside ``max_num_inverters``, which tells
    an AhoyDTU's answer apart. An entry without a position or a serial names
    no inverter and is left out, and so is one switched off in the AhoyDTU,
    which it does not ask.
    """

    if not isinstance(payload, dict):
        return None
    inverters = payload.get("inverter")
    if not isinstance(inverters, list) or "max_num_inverters" not in payload:
        return None
    listed = []
    for item in inverters:
        if not isinstance(item, dict) or item.get("enabled") is False:
            continue
        inverter_id = _inverter_id(item.get("id"))
        serial = item.get("serial")
        if inverter_id is None or not isinstance(serial, str) or not serial.strip() or serial.strip() == "-":
            continue
        name = item.get("name")
        listed.append((inverter_id, serial.strip(), name.strip() if isinstance(name, str) else ""))
    return tuple(listed)


def select_inverter(listed, serial):
    """``(id, serial)`` of the inverter ``serial`` names, or of the only one when no serial is set."""

    if listed is None:
        raise AhoyDtuAnswerError(UNSUPPORTED_ANSWER)
    if serial is None:
        if len(listed) != 1:
            raise AhoyDtuAnswerError(f"the AhoyDTU lists {len(listed)} inverters; set serial to choose one")
        inverter_id, found, _name = listed[0]
        return inverter_id, found
    wanted = str(serial).strip().lower()
    for inverter_id, found, _name in listed:
        if found.lower() == wanted:
            return inverter_id, found
    raise AhoyDtuAnswerError(f"the AhoyDTU lists no inverter {serial}")


def _seconds(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def availability(payload, inverter_id):
    """``(answers, age)``: whether the inverter answers the AhoyDTU, and how many seconds ago it last did.

    The age is ``None`` while the AhoyDTU has no clock or has not heard from
    the inverter yet.
    """

    if not isinstance(payload, dict) or not isinstance(payload.get("inverter"), list):
        raise AhoyDtuAnswerError(UNSUPPORTED_ANSWER)
    generic = payload.get("generic")
    now = _seconds(generic.get("ts_now")) if isinstance(generic, dict) else None
    for item in payload["inverter"]:
        if isinstance(item, dict) and _inverter_id(item.get("id")) == inverter_id:
            last = _seconds(item.get("ts_last_success"))
            age = float(max(0, now - last)) if now is not None and last is not None else None
            return item.get("is_avail") is True, age
    raise AhoyDtuAnswerError(f"the AhoyDTU's index has no inverter {inverter_id}")


def _field_power(channel):
    if not isinstance(channel, list) or len(channel) <= POWER_FIELD:
        return None
    return plausible_power(channel[POWER_FIELD])


def _limit_w(payload):
    share = plausible_power(payload.get("power_limit_read"))
    maximum = plausible_power(payload.get("max_pwr"))
    if share is None or maximum is None or not 0 < share <= 100 or maximum <= 0:
        return None
    return share / 100.0 * maximum


def parse_inverter(payload, serial, age):
    """Map an answer of ``/api/inverter/id/<id>`` onto a reading of an inverter that answers."""

    channels = payload.get("ch") if isinstance(payload, dict) else None
    if not isinstance(channels, list) or not channels:
        raise AhoyDtuAnswerError(UNSUPPORTED_ANSWER)
    output_w = _field_power(channels[0])
    if output_w is None:
        raise AhoyDtuAnswerError("the answer carries no AC power for the inverter")
    return InverterReading(
        serial=serial,
        reachable=True,
        data_age_seconds=age,
        output_w=output_w,
        pv_inputs_w=tuple(_field_power(channel) for channel in channels[1:]),
        limit_w=_limit_w(payload),
    )


class AhoyDtuDevice(HttpInverterReader):
    """One configured inverter, read through its AhoyDTU's web API on a thread of its own."""

    EVENT = "ahoydtu_http"
    LABEL = "the AhoyDTU"

    def __init__(self, settings, *, session=None, clock=time.monotonic):
        super().__init__(settings, session=session, clock=clock)
        self.configured_serial = settings["serial"]
        self._inverter = None

    def _forget(self):
        self._inverter = None

    def _read(self):
        """The inverter's channels while it answers; its position is looked up once and kept until a read fails."""

        if self._inverter is None:
            self._inverter = select_inverter(listed_inverters(self._get_json(LIST_PATH)), self.configured_serial)
        inverter_id, serial = self._inverter
        answers, age = availability(self._get_json(INDEX_PATH), inverter_id)
        if not answers:
            return InverterReading(serial=serial, reachable=False, data_age_seconds=age, output_w=0.0, pv_inputs_w=(), limit_w=None)
        return parse_inverter(self._get_json(INVERTER_PATH.format(id=inverter_id)), serial, age)


class AhoyDtuDeviceRuntime(HttpInverterRuntime):
    """The ``ahoydtu_http`` entries of ``devices[]``, each read on a thread of its own."""


def build_ahoydtu_device_runtime(device_configs, *, session_factory=requests.Session):
    """Build the runtime for the enabled AhoyDTU entries, or ``None`` if there are none."""

    from ems.config import ahoydtu_http_device_settings
    from ems.read_only_devices import AHOYDTU_HTTP_DEVICE_TYPE

    return build_http_inverter_runtime(
        device_configs,
        kind=AHOYDTU_HTTP_DEVICE_TYPE,
        settings=ahoydtu_http_device_settings,
        reader=AhoyDtuDevice,
        runtime=AhoyDtuDeviceRuntime,
        session_factory=session_factory,
    )

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""An APsystems EZ1 microinverter, read from its local API and never controlled.

With *Local Mode* switched on in the APsystems app, the EZ1 answers ``GET``
requests on port 8050. ``/getOutputData`` carries the power of each of its two
PV inputs (``p1``, ``p2``, W) and their energy; ``/getDeviceInfo`` its serial
(``deviceId``), firmware (``devVer``) and output range. Every answer carries
``"message": "SUCCESS"`` when it holds data. The EZ1 reports no AC power of its
own: what it puts out is the sum of its inputs, as the APsystems app shows it.
Its setters (``/setMaxPower``, ``/setOnOff``) are ``GET`` requests too and are
never asked.

The EZ1 is powered by its panels, so it stops answering at dusk: a connection
it refuses or lets time out after it last produced at most
:data:`~ems.http_inverter.DUSK_OUTPUT_W` is its 0 W, not a failed read.
"""

import requests

from ems.http_inverter import (
    HttpInverterReader,
    HttpInverterRuntime,
    InverterAnswerError,
    InverterReading,
    build_http_inverter_runtime,
    plausible_power,
)

OUTPUT_PATH = "/getOutputData"
INFO_PATH = "/getDeviceInfo"
SUCCESS = "SUCCESS"
INPUTS = ("p1", "p2")


class Ez1AnswerError(InverterAnswerError):
    """The EZ1 answered, but not with its data."""


def answer_data(payload):
    """The ``data`` of an answer that says ``SUCCESS``."""

    if not isinstance(payload, dict) or payload.get("message") != SUCCESS or not isinstance(payload.get("data"), dict):
        raise Ez1AnswerError("the EZ1 answered without data; is Local Mode on in the APsystems app?")
    return payload["data"]


def device_info(payload):
    """``(serial, firmware)`` of an EZ1's ``/getDeviceInfo`` answer, or ``None`` for an answer no EZ1 gives."""

    try:
        data = answer_data(payload)
    except Ez1AnswerError:
        return None
    serial = data.get("deviceId") or payload.get("deviceId")
    firmware = data.get("devVer")
    if not isinstance(serial, str) or not serial.strip() or not isinstance(firmware, str) or not firmware.upper().startswith("EZ1"):
        return None
    return serial.strip(), firmware.strip()


def parse_output(payload):
    """Map an answer of ``/getOutputData`` onto a reading."""

    data = answer_data(payload)
    inputs = tuple(plausible_power(data.get(key)) for key in INPUTS)
    if all(value is None for value in inputs):
        raise Ez1AnswerError("the answer carries no power of the EZ1's inputs")
    serial = payload.get("deviceId")
    return InverterReading(
        serial=serial.strip() if isinstance(serial, str) else "",
        reachable=True,
        data_age_seconds=0.0,
        output_w=float(sum(value for value in inputs if value is not None)),
        pv_inputs_w=inputs,
        limit_w=None,
    )


class Ez1Device(HttpInverterReader):
    """One APsystems EZ1, read over its local API on a thread of its own."""

    EVENT = "apsystems_ez1"
    LABEL = "the EZ1"
    SILENT_WHEN_OFF = True

    def _read(self):
        return parse_output(self._get_json(OUTPUT_PATH))


class Ez1DeviceRuntime(HttpInverterRuntime):
    """The ``apsystems_ez1`` entries of ``devices[]``, each read on a thread of its own."""


def build_ez1_device_runtime(device_configs, *, session_factory=requests.Session):
    """Build the runtime for the enabled EZ1 entries, or ``None`` if there are none."""

    from ems.config import apsystems_ez1_device_settings
    from ems.read_only_devices import APSYSTEMS_EZ1_DEVICE_TYPE

    return build_http_inverter_runtime(
        device_configs,
        kind=APSYSTEMS_EZ1_DEVICE_TYPE,
        settings=apsystems_ez1_device_settings,
        reader=Ez1Device,
        runtime=Ez1DeviceRuntime,
        session_factory=session_factory,
    )

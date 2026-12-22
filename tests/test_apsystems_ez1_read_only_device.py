# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""An APsystems EZ1 microinverter, read over its local API, shown and never controlled.

With Local Mode on, the EZ1 answers ``GET /getOutputData`` on port 8050 with
the power of its two inputs. It is powered by its panels, so it goes silent
at dusk. The answers follow the APsystems-EZ1-API client library; no
installation has confirmed them.
"""

import pytest
import requests

from ems import config as cfg
from ems.apsystems_ez1 import (
    OUTPUT_PATH,
    Ez1AnswerError,
    Ez1Device,
    Ez1DeviceRuntime,
    build_ez1_device_runtime,
    device_info,
    parse_output,
)
from ems.read_only_devices import is_read_only_device_config

pytestmark = [
    pytest.mark.power_control,
    pytest.mark.unit,
]

ZENDURE = {"name": "WR1", "ip": "192.0.2.1", "sn": "SN1", "max_power": 800}


def _entry(**values):
    return {"name": "Balcony", "type": "apsystems_ez1", "ip": "192.0.2.90", **values}


def _output(p1=212.0, p2=198.5, message="SUCCESS"):
    return {"data": {"p1": p1, "e1": 1.2, "te1": 310.4, "p2": p2, "e2": 1.1, "te2": 305.9}, "message": message, "deviceId": "E07000012345"}


class _Response:
    def __init__(self, payload=None, status=200):
        self.payload = payload
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error")

    def json(self):
        return self.payload


class _Session:
    """Answers each GET with the next item; records every request, and refuses all but GET."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def get(self, url, params=None, timeout=None):
        self.requests.append(url)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def close(self):
        self.closed = True

    def __getattr__(self, name):
        raise AssertionError(f"the EZ1 reader sent {name}")


def _device(session, **values):
    return Ez1Device(cfg.apsystems_ez1_device_settings(_entry(**values)), session=session, clock=lambda: 1000.0)


def test_an_ez1_entry_is_read_only_and_never_a_control_device():
    assert is_read_only_device_config(_entry()) is True
    assert cfg.http_control_device_configs([ZENDURE, _entry()]) == [ZENDURE]
    assert cfg.apsystems_ez1_device_settings(_entry()) == {"name": "Balcony", "host": "192.0.2.90", "port": 8050}
    with pytest.raises(ValueError, match="APsystems EZ1 device Balcony requires ip"):
        cfg.apsystems_ez1_device_settings(_entry(ip=""))


def test_the_output_is_the_sum_of_the_two_inputs():
    reading = parse_output(_output())
    assert (reading.serial, reading.output_w, reading.pv_inputs_w, reading.limit_w) == ("E07000012345", 410.5, (212.0, 198.5), None)
    assert parse_output(_output(p2="x")).pv_inputs_w == (212.0, None)


def test_an_answer_without_success_or_without_power_is_no_reading():
    with pytest.raises(Ez1AnswerError, match="Local Mode"):
        parse_output(_output(message="FAILED"))
    with pytest.raises(Ez1AnswerError, match="no power"):
        parse_output(_output(p1=None, p2=None))


def test_the_device_info_tells_an_ez1_apart():
    info = {"data": {"deviceId": "E07000012345", "devVer": "EZ1 1.6.6", "ssid": "home", "ipAddr": "192.0.2.90", "minPower": "30", "maxPower": "800"}, "message": "SUCCESS", "deviceId": "E07000012345"}
    assert device_info(info) == ("E07000012345", "EZ1 1.6.6")
    assert device_info({**info, "data": {**info["data"], "devVer": "DS3 1.0"}}) is None
    assert device_info({"message": "SUCCESS"}) is None


def test_a_poll_asks_only_the_output_by_get():
    session = _Session(_Response(_output()))
    device = _device(session)

    assert device.poll_once() == 5.0

    assert session.requests == [f"http://192.0.2.90:8050{OUTPUT_PATH}"]
    assert (device.status().online, device.status().reading.output_w) == (True, 410.5)


def test_silence_after_dusk_is_its_zero_and_silence_in_daylight_is_unmeasured():
    dusk = _device(_Session(_Response(_output(p1=10.0, p2=8.0)), requests.ConnectTimeout("off")))
    dusk.poll_once()
    dusk.poll_once()
    assert (dusk.status().online, dusk.status().measured_zero) == (False, True)

    daylight = _device(_Session(_Response(_output()), requests.ConnectionError("gone")))
    daylight.poll_once()
    daylight.poll_once()
    assert (daylight.status().online, daylight.status().measured_zero) == (False, False)


def test_an_ez1_that_has_not_answered_since_the_start_is_unmeasured_and_logged(caplog):
    device = _device(_Session(requests.ConnectTimeout("wrong address")))

    with caplog.at_level("WARNING"):
        device.poll_once()

    assert (device.status().online, device.status().measured_zero) == (False, False)
    assert "event=apsystems_ez1_read_error" in caplog.text


def test_an_answer_that_is_not_silence_is_a_failed_read_even_at_dusk():
    device = _device(_Session(_Response(_output(message="FAILED"))))

    device.poll_once()

    assert (device.status().online, device.status().measured_zero) == (False, False)


def test_the_runtime_takes_the_enabled_entries_and_tiles_them_as_read_only():
    runtime = build_ez1_device_runtime([ZENDURE, _entry(), _entry(name="Off", enabled=False)], session_factory=lambda: _Session(_Response(_output())))

    assert isinstance(runtime, Ez1DeviceRuntime)
    runtime._devices[0].poll_once()
    tile = runtime.tiles()[0]
    assert (tile["name"], tile["source"], tile["history_fields"]) == ("Balcony", "read_only", ("output", "solar", "solar1", "solar2"))
    assert build_ez1_device_runtime([ZENDURE]) is None

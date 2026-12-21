# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""An inverter an AhoyDTU reads, taken from its web API, shown and never controlled.

AhoyDTU 0.8 names its inverters at ``/api/inverter/list``, says at
``/api/index`` whether each answers and when it last did, and carries the
channels at ``/api/inverter/id/<id>``. The answers here follow
``src/web/RestApi.h`` of AhoyDTU 0.8.156; no installation has confirmed them.
"""

import pytest
import requests

from ems import config as cfg
from ems.ahoydtu_http import (
    INDEX_PATH,
    INVERTER_PATH,
    LIST_PATH,
    UNSUPPORTED_ANSWER,
    AhoyDtuAnswerError,
    AhoyDtuDevice,
    AhoyDtuDeviceRuntime,
    availability,
    build_ahoydtu_device_runtime,
    listed_inverters,
    parse_inverter,
    select_inverter,
)
from ems.read_only_devices import is_read_only_device_config

pytestmark = [
    pytest.mark.power_control,
    pytest.mark.unit,
]

ZENDURE = {"name": "WR1", "ip": "192.0.2.1", "sn": "SN1", "max_power": 800}
SERIAL = "114182937283"
NOW = 1_766_400_000


def _entry(**values):
    return {"name": "HM-800", "type": "ahoydtu_http", "ip": "192.0.2.80", "serial": SERIAL, **values}


def _list(*inverters):
    return {"inverter": list(inverters), "interval": "15", "max_num_inverters": 10, "rstMid": False}


def _listed(inverter_id=0, serial=SERIAL, *, enabled=True, name="HM-800"):
    return {"enabled": enabled, "id": inverter_id, "name": name, "serial": serial, "channels": 2, "ch_name": ["A", "B"]}


def _index(inverter_id=0, *, avail=True, last=NOW - 4, now=NOW):
    return {
        "generic": {"ts_now": now, "version": "0.8.156", "env": "esp32-wroom32"},
        "inverter": [{"enabled": True, "id": inverter_id, "name": "HM-800", "cur_pwr": 412.5, "is_avail": avail, "is_producing": avail, "ts_last_success": last}],
        "disNightComm": False,
        "warnings": [],
    }


def _inverter(*, ac=412.5, dc=(220.4, 205.1), limit=75.0, max_pwr=800):
    ac_fields = [231.2, 1.78, ac, 50.0, 1.0, 31.0, 1234.5, 2100.0, sum(dc), 96.5, 0.0, 600.0, 45.0]
    dc_fields = [[33.1, 6.6, value, 1050.0, 600.5, 52.4, 420.0] for value in dc]
    return {
        "id": 0, "enabled": True, "name": "HM-800", "serial": SERIAL, "version": "10012",
        "power_limit_read": limit, "power_limit_ack": True, "max_pwr": max_pwr, "ts_last_success": NOW - 4,
        "generation": 0, "status": 2, "alarm_cnt": 0, "rssi": -60,
        "ch": [ac_fields, *dc_fields], "ch_name": ["AC", "A", "B"], "ch_max_pwr": [None, 420, 420],
    }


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
    """Answers each GET by its path; records every request, and refuses all but GET."""

    def __init__(self, answers):
        self.answers = answers
        self.requests = []

    def get(self, url, params=None, timeout=None):
        path = url.split(":80", 1)[1]
        self.requests.append(path)
        answer = self.answers[path]
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def close(self):
        self.closed = True

    def __getattr__(self, name):
        raise AssertionError(f"the AhoyDTU reader sent {name}")


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _answers(*, listing=None, index=None, inverter=None):
    return {
        LIST_PATH: _Response(listing or _list(_listed())),
        INDEX_PATH: index if isinstance(index, list) else _Response(index or _index()),
        INVERTER_PATH.format(id=0): _Response(inverter or _inverter()),
    }


def _device(session, clock=None, **values):
    return AhoyDtuDevice(cfg.ahoydtu_http_device_settings(_entry(**values)), session=session, clock=clock or _Clock())


def test_an_ahoydtu_entry_is_read_only_and_never_a_control_device():
    assert is_read_only_device_config(_entry()) is True
    assert cfg.http_control_device_configs([ZENDURE, _entry()]) == [ZENDURE]


def test_the_entry_is_validated_like_an_opendtus_with_its_own_name():
    settings = cfg.ahoydtu_http_device_settings(_entry())
    assert settings == {"name": "HM-800", "host": "192.0.2.80", "port": 80, "serial": SERIAL, "max_age_seconds": 60}
    with pytest.raises(ValueError, match="AhoyDTU device HM-800: serial must be"):
        cfg.ahoydtu_http_device_settings(_entry(serial="no serial!"))
    with pytest.raises(ValueError, match="AhoyDTU device HM-800: ip must be"):
        cfg.ahoydtu_http_device_settings(_entry(ip="http://192.0.2.80"))


def test_the_list_names_the_enabled_inverters_and_tells_an_ahoydtu_apart():
    listing = _list(_listed(0), _listed(1, "114100000002", enabled=False), _listed(2, "-"), {"id": 3, "name": "x"})
    assert listed_inverters(listing) == ((0, SERIAL, "HM-800"),)
    assert listed_inverters({"inverter": []}) is None
    assert listed_inverters({"inverters": [], "total": {}}) is None


def test_a_serial_chooses_the_inverter_and_without_one_only_a_single_one_is_taken():
    listed = ((0, SERIAL, "A"), (1, "114100000002", "B"))
    assert select_inverter(listed, "114100000002") == (1, "114100000002")
    assert select_inverter(listed[:1], None) == (0, SERIAL)
    with pytest.raises(AhoyDtuAnswerError, match="lists 2 inverters; set serial"):
        select_inverter(listed, None)
    with pytest.raises(AhoyDtuAnswerError, match="no inverter 999999"):
        select_inverter(listed, "999999")
    with pytest.raises(AhoyDtuAnswerError, match="not 0.9"):
        select_inverter(None, SERIAL)


def test_the_index_says_whether_the_inverter_answers_and_how_long_ago():
    assert availability(_index(), 0) == (True, 4.0)
    assert availability(_index(avail=False), 0) == (False, 4.0)
    assert availability(_index(now=0), 0) == (True, None)
    with pytest.raises(AhoyDtuAnswerError, match="no inverter 5"):
        availability(_index(), 5)
    with pytest.raises(AhoyDtuAnswerError, match="not 0.9"):
        availability({"generic": {}, "id": 0}, 0)


def test_the_channels_carry_the_ac_power_each_input_and_the_limit_in_watts():
    reading = parse_inverter(_inverter(), SERIAL, 4.0)
    assert (reading.output_w, reading.pv_inputs_w, reading.limit_w) == (412.5, (220.4, 205.1), 600.0)
    assert parse_inverter(_inverter(limit=0), SERIAL, 4.0).limit_w is None
    assert parse_inverter(_inverter(max_pwr=0), SERIAL, 4.0).limit_w is None
    with pytest.raises(AhoyDtuAnswerError, match="not 0.9"):
        parse_inverter({"id": 0, "AC": {"P_AC": 1.0}}, SERIAL, 4.0)
    with pytest.raises(AhoyDtuAnswerError, match="no AC power"):
        parse_inverter({**_inverter(), "ch": [[1.0, 2.0]]}, SERIAL, 4.0)


def test_one_poll_reads_the_list_once_then_the_index_and_the_channels_by_get_only():
    session = _Session(_answers())
    device = _device(session)

    assert device.poll_once() == 5.0
    device.poll_once()

    assert session.requests == [LIST_PATH, INDEX_PATH, "/api/inverter/id/0", INDEX_PATH, "/api/inverter/id/0"]
    status = device.status()
    assert (status.online, status.reading.output_w, status.reading.solar_w) == (True, 412.5, 425.5)


def test_an_inverter_that_does_not_answer_after_dusk_is_off_without_asking_its_channels():
    session = _Session(_answers(index=_index(avail=False)))
    device = _device(session)

    device.poll_once()

    assert "/api/inverter/id/0" not in session.requests
    status = device.status()
    assert (status.online, status.measured_zero, status.error) == (False, True, "the AhoyDTU does not reach the inverter")


def test_an_inverter_lost_while_it_produced_is_unmeasured():
    session = _Session(_answers(index=[_Response(_index()), _Response(_index(avail=False))]))
    device = _device(session)

    device.poll_once()
    device.poll_once()

    assert (device.status().online, device.status().measured_zero) == (False, False)


def test_an_answer_older_than_the_maximum_age_or_without_a_clock_is_no_reading():
    old = _device(_Session(_answers(index=_index(last=NOW - 120))))
    old.poll_once()
    assert (old.status().online, old.status().error) == (False, "the AhoyDTU's last answer from the inverter is 120.0 s old")

    clockless = _device(_Session(_answers(index=_index(now=0))))
    clockless.poll_once()
    assert clockless.status().error == "the AhoyDTU does not say when it last heard from the inverter"


def test_an_ahoydtu_0_9_is_refused_with_a_message_that_says_so():
    session = _Session({LIST_PATH: _Response({"generic": {}, "ts_ref": 0, "inverter": [_listed()], "fields": []}), INDEX_PATH: _Response({}), INVERTER_PATH.format(id=0): _Response({})})
    device = _device(session)

    device.poll_once()

    assert device.status().error == UNSUPPORTED_ANSWER


def test_a_failed_read_forgets_the_position_and_asks_the_list_again():
    session = _Session(_answers(index=[requests.ConnectionError("down"), _Response(_index())]))
    device = _device(session)

    device.poll_once()
    assert device.status().measured_zero is False
    device.poll_once()

    assert session.requests == [LIST_PATH, INDEX_PATH, LIST_PATH, INDEX_PATH, "/api/inverter/id/0"]


def test_the_runtime_takes_the_enabled_entries_and_tiles_them_as_read_only():
    sessions = []

    def factory():
        sessions.append(_Session(_answers()))
        return sessions[-1]

    runtime = build_ahoydtu_device_runtime([ZENDURE, _entry(), _entry(name="Off", enabled=False)], session_factory=factory)

    assert isinstance(runtime, AhoyDtuDeviceRuntime)
    assert runtime.names == ["HM-800"]
    runtime._devices[0].poll_once()
    tile = runtime.tiles()[0]
    assert (tile["source"], tile["online"], tile["history_fields"]) == ("read_only", True, ("output", "solar", "solar1", "solar2", "output_limit"))
    assert build_ahoydtu_device_runtime([ZENDURE]) is None

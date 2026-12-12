# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A PV inverter read through its SunSpec models over Modbus TCP, never controlled.

The register maps follow the SunSpec model definitions (sunspec/models): the
``SunS`` marker, model 1 (common, 66 registers), an inverter model (101 to 103
with scale factors, 111 to 113 as float32), optionally model 160 (MPPT inputs,
8 fixed points and 20 per input) and a meter model after it, as a SolarEdge
with its meter serves them. The Modbus client is a fake; no test reaches a
device.
"""

import struct
import threading
from types import SimpleNamespace

import pytest

from dashboard.telemetry import build_dashboard_snapshot
from ems import config as cfg
from ems.clients import create_grid_meter_client
from ems.e3dc_modbus import ModbusError
from ems.history.influx_writer import build_telemetry_lines
from ems.read_only_devices import build_read_only_devices, is_read_only_device_config
from ems.sunspec import (
    InverterModels,
    SunSpecError,
    SunSpecLink,
    SunSpecLinks,
    locate_inverter,
    read_inverter,
)
from ems.sunspec_inverter import (
    SunSpecInverterDevice,
    SunSpecInverterRuntime,
    build_sunspec_inverter_runtime,
)
from ems.zendure_mqtt.config_entries import has_runtime_control_device
from test_sunspec_grid_meter import FakeModbus

pytestmark = [
    pytest.mark.power_control,
    pytest.mark.unit,
]

ZENDURE = {"name": "WR1", "ip": "192.0.2.10", "sn": "SN1"}
HOST = "192.0.2.71"


def _entry(**values):
    return {"name": "SolarEdge", "type": "sunspec_modbus", "ip": HOST, "port": 1502, **values}


def _string(text, size):
    raw = text.encode("latin-1").ljust(size * 2, b"\x00")
    return list(struct.unpack(f">{size}H", raw))


def _float_registers(value):
    return list(struct.unpack(">HH", struct.pack(">f", value)))


def inverter_map(
    model_id=103,
    *,
    base=40000,
    power=4120,
    power_sf=-1,
    energy=12_345_678,
    energy_sf=0,
    dc=4300,
    dc_sf=-1,
    temperature=452,
    temperature_sf=-1,
    state=4,
    floats=None,
    mppt=None,
    mppt_sf=0,
    meter=False,
):
    regs = {base: 0x5375, base + 1: 0x6E53, base + 2: 1, base + 3: 66}
    for offset, value in enumerate(_string("SolarEdge", 16) + _string("SE9K", 16)):
        regs[base + 4 + offset] = value
    for offset, value in enumerate(_string("7E123456", 16)):
        regs[base + 52 + offset] = value
    address = base + 2 + 68
    if model_id in (101, 102, 103):
        points = {12: power, 13: power_sf, 22: energy >> 16, 23: energy & 0xFFFF, 24: energy_sf, 29: dc, 30: dc_sf, 31: temperature, 35: temperature_sf, 36: state}
        length = 50
    else:
        points = {}
        for offset, value in (floats or {}).items():
            points[offset], points[offset + 1] = _float_registers(value)
        points[46] = state
        length = 60
    regs[address], regs[address + 1] = model_id, length
    for offset, value in points.items():
        regs[address + 2 + offset] = value & 0xFFFF
    address += 2 + length
    if mppt is not None:
        length = 8 + 20 * len(mppt)
        regs[address], regs[address + 1] = 160, length
        regs[address + 2 + 2] = mppt_sf & 0xFFFF
        regs[address + 2 + 6] = len(mppt)
        for index, (label, watts) in enumerate(mppt):
            module = address + 2 + 8 + index * 20
            regs[module] = index + 1
            for offset, value in enumerate(_string(label, 8)):
                regs[module + 1 + offset] = value
            regs[module + 11] = 0xFFFF if watts is None else watts
        address += 2 + length
    if meter:
        regs[address], regs[address + 1] = 203, 105
        regs[address + 18] = (-1234) & 0xFFFF
        regs[address + 22] = (-1) & 0xFFFF
        address += 2 + 105
    regs[address] = 0xFFFF
    return regs


def _client(regs):
    return FakeModbus(regs)


# --- the entry -----------------------------------------------------------------------


def test_a_sunspec_entry_is_read_only_and_never_a_control_device():
    assert is_read_only_device_config(_entry()) is True
    assert is_read_only_device_config({"type": " SunSpec_Modbus "}) is True
    assert cfg.http_control_device_configs([ZENDURE, _entry()]) == [ZENDURE]
    grouped = cfg.config_control_devices_by_gate({"devices": [ZENDURE, _entry()]})
    assert [item["name"] for items in grouped.values() for item in items] == ["WR1"]
    assert has_runtime_control_device({"devices": [_entry()]}) is False


def test_the_settings_need_a_name_and_an_address_and_default_port_and_unit():
    assert cfg.sunspec_modbus_device_settings({"name": "PV", "ip": HOST}) == {"name": "PV", "host": HOST, "port": 502, "unit_id": 1}
    assert cfg.sunspec_modbus_device_settings(_entry(unit_id=71))["port"] == 1502
    with pytest.raises(ValueError, match="name"):
        cfg.sunspec_modbus_device_settings({"ip": HOST})
    with pytest.raises(ValueError, match="ip"):
        cfg.sunspec_modbus_device_settings({"name": "PV"})
    with pytest.raises(ValueError, match="unit_id"):
        cfg.sunspec_modbus_device_settings(_entry(unit_id=300))


def test_a_disabled_entry_builds_nothing():
    assert build_sunspec_inverter_runtime([_entry(enabled=False)]) is None
    assert build_sunspec_inverter_runtime([ZENDURE]) is None


# --- the register map ----------------------------------------------------------------


def test_the_inverter_model_and_the_mppt_model_are_found_between_common_and_meter():
    regs = inverter_map(mppt=[("PV1", 2100), ("PV2", 2000)], meter=True)

    assert locate_inverter(_client(regs)) == InverterModels(103, 40070, 40122, 48)


def test_a_device_without_an_inverter_model_is_refused():
    regs = {40000: 0x5375, 40001: 0x6E53, 40002: 1, 40003: 66, 40070: 203, 40071: 105, 40177: 0xFFFF}

    with pytest.raises(SunSpecError, match="no inverter model"):
        locate_inverter(_client(regs))


def test_an_int_model_reads_power_energy_dc_power_temperature_and_state():
    client = _client(inverter_map())
    reading = read_inverter(client, locate_inverter(client))

    assert reading.output_w == pytest.approx(412.0)
    assert reading.solar_w == pytest.approx(430.0)
    assert reading.pv_inputs_w == ()
    assert reading.energy_wh == 12_345_678
    assert reading.temperature_c == pytest.approx(45.2)
    assert reading.state == "mppt"


def test_a_float_model_reads_the_same_points():
    client = _client(inverter_map(113, floats={20: 3050.5, 30: 9_876_543.0, 36: 3200.0, 38: 41.5}, state=5))
    reading = read_inverter(client, locate_inverter(client))

    assert (reading.output_w, reading.solar_w, reading.energy_wh, reading.temperature_c, reading.state) == (
        3050.5,
        3200.0,
        9_876_543.0,
        41.5,
        "throttled",
    )


def test_the_mppt_inputs_are_the_pv_and_a_hybrid_s_storage_inputs_are_left_out():
    """A Fronius GEN24 lists its battery as inputs 3 and 4 of model 160."""

    client = _client(inverter_map(mppt=[("MPPT1", 1800), ("MPPT2", 1500), ("StCha 3", 700), ("StDisCha 4", 0)]))
    reading = read_inverter(client, locate_inverter(client))

    assert reading.pv_inputs_w == (1800.0, 1500.0)
    assert reading.solar_w == 3300.0


def test_an_input_without_power_is_none_and_the_others_keep_their_number():
    client = _client(inverter_map(mppt=[("PV1", None), ("PV2", 900)], mppt_sf=1))
    reading = read_inverter(client, locate_inverter(client))

    assert reading.pv_inputs_w == (None, 9000.0)
    assert reading.solar_w == 9000.0


def test_a_resting_inverter_that_leaves_its_power_unreported_produces_zero():
    client = _client(inverter_map(power=0x8000, dc=0x8000, state=2))
    reading = read_inverter(client, locate_inverter(client))

    assert (reading.output_w, reading.solar_w, reading.state) == (0.0, 0.0, "sleeping")


def test_a_running_inverter_that_leaves_its_power_unreported_is_refused():
    client = _client(inverter_map(power=0x8000, state=4))

    with pytest.raises(SunSpecError, match="does not report its AC power"):
        read_inverter(client, locate_inverter(client))


def test_points_the_inverter_does_not_implement_are_none():
    client = _client(inverter_map(energy=0, dc=0x8000, temperature=0x8000))
    reading = read_inverter(client, locate_inverter(client))

    assert (reading.energy_wh, reading.solar_w, reading.temperature_c) == (None, None, None)


def test_a_hybrid_that_charges_from_the_grid_reports_its_negative_power():
    client = _client(inverter_map(power=(-24330) & 0xFFFF, power_sf=-1, state=4))

    assert read_inverter(client, locate_inverter(client)).output_w == pytest.approx(-2433.0)


@pytest.mark.parametrize(
    "values",
    [
        {"power": 20000, "power_sf": 2},
        {"power": 4120, "power_sf": 11},
        {"power": 4120, "power_sf": -11},
    ],
)
def test_an_implausible_power_or_scale_factor_is_a_failed_read(values):
    client = _client(inverter_map(state=4, **values))

    with pytest.raises(SunSpecError, match="does not report its AC power"):
        read_inverter(client, locate_inverter(client))


@pytest.mark.parametrize(
    "cabinet, sink, expected",
    [(0, 452, 45.2), (318, 452, 45.2), (318, 0x8000, 31.8), (0, 0, None), (2000, 0x8000, None), (0x8000, 1600, None)],
)
def test_the_temperature_is_the_heat_sink_s_else_the_cabinet_s(cabinet, sink, expected):
    """SolarEdge publishes only the heat sink (40103) and leaves the cabinet (40102) at 0."""

    regs = inverter_map(temperature=cabinet)
    regs[40070 + 2 + 32] = sink
    client = _client(regs)
    temperature = read_inverter(client, locate_inverter(client)).temperature_c

    assert temperature == (None if expected is None else pytest.approx(expected))


def test_a_float_model_s_heat_sink_and_negative_energy():
    client = _client(inverter_map(113, floats={20: 500.0, 30: -5.0, 38: 30.0, 40: 41.5}))
    reading = read_inverter(client, locate_inverter(client))

    assert (reading.energy_wh, reading.temperature_c) == (None, 41.5)


@pytest.mark.parametrize("count", [17, 3])
def test_an_mppt_model_that_cannot_be_held_to_its_own_size_falls_back_to_the_dc_power(count):
    regs = inverter_map(mppt=[("PV1", 2100), ("PV2", 2000)])
    regs[40070 + 2 + 50 + 2 + 6] = count
    client = _client(regs)
    reading = read_inverter(client, locate_inverter(client))

    assert reading.pv_inputs_w == ()
    assert reading.solar_w == pytest.approx(430.0)


def test_only_the_first_mppt_model_of_the_chain_is_read():
    regs = inverter_map(mppt=[("PV1", 2100), ("PV2", 2000)])
    second = 40122 + 2 + 48
    regs[second], regs[second + 1] = 160, 28
    regs[second + 2 + 6] = 1
    regs[second + 2 + 8 + 11] = 9999
    regs[second + 2 + 28] = 0xFFFF
    client = _client(regs)

    assert read_inverter(client, locate_inverter(client)).pv_inputs_w == (2100.0, 2000.0)


def test_the_first_inverter_model_of_the_chain_is_read():
    regs = inverter_map(power=4120)
    regs[40122], regs[40123] = 113, 60
    for offset, value in enumerate(struct.unpack(">HH", struct.pack(">f", 9999.0))):
        regs[40124 + 20 + offset] = value
    regs[40124 + 60] = 0xFFFF
    client = _client(regs)

    assert locate_inverter(client).model_id == 103
    assert read_inverter(client, locate_inverter(client)).output_w == pytest.approx(412.0)


# --- the reader ------------------------------------------------------------------------


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _link(*clients, timeout=3.0):
    built = []
    pending = list(clients)

    def factory(host, *, port, unit_id, timeout):
        built.append((host, port, unit_id))
        return pending.pop(0)

    link = SunSpecLink(HOST, 1502, timeout=timeout, client_factory=factory)
    link.built = built
    return link


def _device(link, clock=None):
    return SunSpecInverterDevice(cfg.sunspec_modbus_device_settings(_entry()), link.unit(1), clock=clock or _Clock())


def test_a_read_keeps_the_reading_and_comes_back_after_the_poll_interval():
    device = _device(_link(_client(inverter_map())))

    assert device.poll_once() == 5.0
    status = device.status()
    assert status.online is True and status.error is None
    assert status.reading.output_w == pytest.approx(412.0)


def test_a_failed_read_drops_the_models_and_the_connection_and_backs_off(caplog):
    caplog.set_level("INFO")
    broken = FakeModbus(inverter_map(), fail_after=5)
    healthy = _client(inverter_map(113, floats={20: 100.0}))
    link = _link(broken, healthy)
    device = _device(link)

    device.poll_once()
    assert device.poll_once() == 1
    assert device.status().online is False
    assert broken.closed and device._models is None
    assert "sunspec_modbus_read_error" in caplog.text

    assert device.poll_once() == 5.0
    assert device.status().reading.output_w == 100.0
    assert len(link.built) == 2
    assert "sunspec_modbus_recovered" in caplog.text


def test_repeated_failures_back_off_up_to_thirty_seconds():
    device = _device(_link(*[FakeModbus({}, fail_after=0) for _ in range(8)]))

    delays = [device.poll_once() for _ in range(7)]

    assert delays == [1, 2, 4, 8, 16, 30.0, 30.0]


def test_a_result_nobody_renewed_goes_stale():
    clock = _Clock()
    device = _device(_link(_client(inverter_map())), clock)
    device.poll_once()

    clock.now += 31
    status = device.status()

    assert status.online is False and status.reading is None


def test_the_reader_runs_on_its_own_thread_until_it_is_closed():
    """Interleaving: the control loop's refresh starts the reader and returns at
    once; the reader's first request happens on its thread, which close() ends."""

    asked = threading.Event()

    class Client(FakeModbus):
        def read_registers(self, address, count, function_code=3, unit_id=None):
            asked.set()
            return super().read_registers(address, count, function_code, unit_id)

    runtime = SunSpecInverterRuntime([_device(_link(Client(inverter_map())))])
    runtime.refresh()
    try:
        assert asked.wait(timeout=10)
    finally:
        runtime.close()

    assert not runtime._devices[0]._thread.is_alive()


# --- one connection per endpoint ------------------------------------------------------------


class _UnitRecording(FakeModbus):
    def __init__(self, regs):
        super().__init__(regs)
        self.units = []

    def read_registers(self, address, count, function_code=3, unit_id=None):
        self.units.append(unit_id)
        return super().read_registers(address, count, function_code, unit_id)


def _shared_links(shared, built):
    def factory(host, *, port, unit_id, timeout):
        built.append((host, port))
        return shared

    return SunSpecLinks(link_factory=lambda host, port: SunSpecLink(host, port, client_factory=factory))


def test_a_meter_and_an_inverter_at_one_address_read_over_one_connection():
    """A SolarEdge takes a single Modbus leader: a second connection would be refused."""

    shared = _client(inverter_map(meter=True))
    built = []
    links = _shared_links(shared, built)
    meter = create_grid_meter_client({"type": "sunspec_modbus", "ip": "solaredge.LOCAL", "port": 1502}, None, sunspec_links=links)
    runtime = build_read_only_devices([_entry(ip="SolarEdge.local")], e3dc_sessions=None, sunspec_links=links)
    [inverter] = runtime._runtimes[0]._devices

    inverter.poll_once()
    power = meter.get_power()

    assert power == pytest.approx(-123.4)
    assert inverter.status().reading.output_w == pytest.approx(412.0)
    assert built == [("solaredge.LOCAL", 1502)]
    assert links.link("SOLAREDGE.local", 1502) is inverter._link.link


def test_a_leader_and_its_follower_at_another_unit_read_over_one_connection():
    shared = _UnitRecording(inverter_map())
    built = []
    links = _shared_links(shared, built)
    runtime = build_read_only_devices(
        [_entry(name="Leader"), _entry(name="Follower", unit_id=2)], e3dc_sessions=None, sunspec_links=links
    )
    leader, follower = runtime._runtimes[0]._devices

    leader.poll_once()
    follower.poll_once()

    assert built == [(HOST, 1502)]
    assert set(shared.units) == {1, 2}
    assert follower.status().online is True


class _AbsentFollower(_UnitRecording):
    """A leader that answers for unit 1 and refuses unit 2 with a Modbus exception."""

    def read_registers(self, address, count, function_code=3, unit_id=None):
        from ems.e3dc_modbus import ModbusExceptionResponse

        if unit_id == 2:
            self.units.append(unit_id)
            raise ModbusExceptionResponse(function_code, 0x0B)
        return super().read_registers(address, count, function_code, unit_id)


def test_a_follower_that_is_not_there_keeps_the_connection_the_leader_and_the_meter_read_over():
    shared = _AbsentFollower(inverter_map(meter=True))
    built = []
    links = _shared_links(shared, built)
    meter = create_grid_meter_client({"type": "sunspec_modbus", "ip": HOST, "port": 1502}, None, sunspec_links=links)
    runtime = build_read_only_devices(
        [_entry(name="Leader"), _entry(name="Follower", unit_id=2)], e3dc_sessions=None, sunspec_links=links
    )
    leader, follower = runtime._runtimes[0]._devices

    for _ in range(3):
        leader.poll_once()
        follower.poll_once()
        meter.get_power()

    assert built == [(HOST, 1502)]
    assert shared.closed is False
    assert follower.status().online is False and leader.status().online is True


def test_a_meter_at_another_unit_reads_that_unit_over_the_shared_link():
    """A Fronius serves its meter at unit 200 behind the inverter at unit 1."""

    shared = _UnitRecording(inverter_map(meter=True))
    links = _shared_links(shared, [])
    meter = create_grid_meter_client({"type": "sunspec_modbus", "ip": HOST, "port": 1502, "unit_id": 200}, None, sunspec_links=links)

    meter.get_power()

    assert set(shared.units) == {200}


def test_a_busy_link_leaves_the_meter_model_it_found():
    shared = _client(inverter_map(meter=True))
    links = SunSpecLinks(link_factory=lambda host, port: SunSpecLink(host, port, timeout=0.05, client_factory=lambda *_a, **_k: shared))
    meter = create_grid_meter_client({"type": "sunspec_modbus", "ip": HOST, "port": 1502}, None, sunspec_links=links)
    meter.get_power()
    link = links.link(HOST, 1502)
    held, release = threading.Event(), threading.Event()

    def inverter_request():
        with link._lock:
            held.set()
            release.wait(timeout=2)

    holder = threading.Thread(target=inverter_request)
    holder.start()
    assert held.wait(timeout=5)
    try:
        meter.get_power()
    finally:
        release.set()
        holder.join(timeout=5)
    reads = len(shared.reads)
    meter.get_power()

    assert len(shared.reads) - reads == 1


def test_a_runtime_built_with_shared_links_leaves_them_to_their_owner():
    """The entry script closes the links after the grid meter it shares them with."""

    shared = _client(inverter_map())
    links = _shared_links(shared, [])
    runtime = build_sunspec_inverter_runtime([_entry()], links)
    runtime._devices[0].poll_once()

    runtime.close()

    assert shared.closed is False
    links.close()
    assert shared.closed is True


def test_a_runtime_built_without_links_closes_the_ones_it_opened():
    client = _client(inverter_map())
    import ems.sunspec_inverter as module

    built = []

    class Links(module.SunSpecLinks):
        def __init__(self):
            super().__init__(link_factory=lambda host, port: SunSpecLink(host, port, client_factory=lambda *_a, **_k: client))
            built.append(self)

    original = module.SunSpecLinks
    module.SunSpecLinks = Links
    try:
        runtime = build_sunspec_inverter_runtime([_entry()])
    finally:
        module.SunSpecLinks = original
    runtime._devices[0].poll_once()

    runtime.close()

    assert len(built) == 1 and client.closed


def test_a_failed_request_drops_the_shared_connection_and_the_next_one_opens_it_again():
    first = FakeModbus(inverter_map(), fail_after=0)
    second = _client(inverter_map())
    link = _link(first, second)

    with pytest.raises(ModbusError):
        link.read_registers(40000, 2, unit_id=1)
    assert first.closed
    assert link.unit(1).read_registers(40000, 2) == (0x5375, 0x6E53)
    assert len(link.built) == 2


def test_a_busy_connection_fails_instead_of_holding_its_caller_up():
    """Interleaving: another role holds the link for longer than the timeout."""

    link = _link(_client(inverter_map()), timeout=0.01)
    link._lock.acquire()
    try:
        with pytest.raises(ModbusError, match="stays busy"):
            link.unit(1).read_registers(40000, 2)
    finally:
        link._lock.release()
    assert link.built == []


def test_a_grid_meter_that_finds_the_connection_busy_keeps_its_value_and_the_connection():
    """Interleaving: the inverter's request holds the link while the control
    loop reads the meter; the meter waits the timeout, keeps its last value and
    leaves the connection the inverter is using open."""

    import time

    shared = _client(inverter_map(meter=True))
    built = []
    links = SunSpecLinks(
        link_factory=lambda host, port: SunSpecLink(host, port, timeout=0.05, client_factory=lambda *_a, **_k: built.append(1) or shared)
    )
    meter = create_grid_meter_client({"type": "sunspec_modbus", "ip": HOST, "port": 1502}, None, sunspec_links=links)
    assert meter.get_power() == pytest.approx(-123.4)

    link = links.link(HOST, 1502)
    held, release = threading.Event(), threading.Event()

    def inverter_request():
        with link._lock:
            held.set()
            release.wait(timeout=2)

    holder = threading.Thread(target=inverter_request)
    holder.start()
    assert held.wait(timeout=5)
    try:
        started = time.monotonic()
        power = meter.get_power()
        waited = time.monotonic() - started
    finally:
        release.set()
        holder.join(timeout=5)

    assert power == pytest.approx(-123.4)
    assert waited < 1.0
    assert shared.closed is False
    assert meter.get_power() == pytest.approx(-123.4)
    assert built == [1]


def test_closing_the_links_closes_every_connection_and_a_client_s_close_leaves_it_open():
    client = _client(inverter_map())
    links = SunSpecLinks(link_factory=lambda host, port: SunSpecLink(host, port, client_factory=lambda *_a, **_k: client))
    unit = links.link(HOST, 502).unit(1)
    unit.read_registers(40000, 2)

    unit.close()
    assert client.closed is False
    links.close()

    assert client.closed


# --- the tile, the dashboard and the history ---------------------------------------


def _runtime(regs):
    device = _device(_link(_client(regs)))
    device.poll_once()
    return SunSpecInverterRuntime([device])


def test_the_tile_is_a_pv_inverter_without_a_battery():
    [tile] = _runtime(inverter_map(mppt=[("PV1", 2100), ("PV2", 2000)])).tiles()

    assert tile["online"] is True
    assert tile["source"] == "read_only"
    assert tile["hardware"] == {"pv": True, "battery": False}
    assert tile["soc_reported"] is False
    assert (tile["state"].output, tile["state"].solar, tile["state"].solar1, tile["state"].solar2) == (412.0, 4100.0, 2100.0, 2000.0)
    assert tile["fields"]["pv_inputs_w"] == [2100.0, 2000.0]
    assert tile["fields"]["output_limit_applicable"] is False
    assert tile["history_fields"] == ("output", "solar", "solar1", "solar2")
    assert tile["state"].pv_inputs_reported == (True, True, False, False)


def test_an_input_the_inverter_does_not_report_is_marked_not_reported():
    [tile] = _runtime(inverter_map(mppt=[("PV1", None), ("PV2", 900)])).tiles()

    assert tile["state"].pv_inputs_reported == (False, True, False, False)
    assert tile["history_fields"] == ("output", "solar", "solar2")


def test_an_inverter_that_reports_no_pv_has_its_output_stand_for_it_and_records_none():
    [tile] = _runtime(inverter_map(dc=0x8000)).tiles()

    assert (tile["state"].output, tile["state"].solar) == (412.0, 412.0)
    assert tile["history_fields"] == ("output",)


def test_an_offline_tile_is_zero_so_no_stale_power_reaches_a_total():
    device = _device(_link(FakeModbus({}, fail_after=0)))
    device.poll_once()
    [tile] = SunSpecInverterRuntime([device]).tiles()

    assert tile["online"] is False
    assert (tile["state"].output, tile["state"].solar) == (0, 0)
    assert "history_fields" not in tile


def test_the_history_records_what_the_inverter_reports():
    lines = build_telemetry_lines([], [], {}, None, timestamp_ns=1, read_only_tiles=_runtime(inverter_map(mppt=[("PV1", 2100)])).tiles())

    assert lines == ["zendure_device,device=SolarEdge,source=read_only available=true,output=412.0,solar=2100.0,solar1=2100.0 1"]


def test_the_dashboard_counts_the_inverter_and_no_state_of_charge():
    controller = SimpleNamespace(
        devices=[SimpleNamespace(name="WR1")],
        runtime_state=None,
        device_online={"WR1": True},
        commanded_total_w=0,
        filtered_load_w=0,
        _dashboard_capabilities=[],
        zendure_mqtt_runtime=None,
        read_only_devices=_runtime(inverter_map()),
    )
    snapshot = build_dashboard_snapshot(
        controller,
        load_w=100,
        states=[SimpleNamespace(solar=400, output=300, pack_out=110, pack_in=10, soc=60)],
        targets=[300],
        effective_targets=[300],
        allocated_total_w=300,
        effective_total_w=300,
        enabled=True,
        max_total_power=1600,
        min_output_limit=35,
    )

    tile = snapshot["devices"]["SolarEdge"]
    assert (tile["read_only"], tile["online"], tile["soc_reported"]) == (True, True, False)
    assert snapshot["pv_total_w"] == pytest.approx(400 + 430)
    assert snapshot["inverter_output_w"] == pytest.approx(300 + 412)
    assert snapshot["average_soc"] == 60.0


# --- diagnostics -----------------------------------------------------------------------


def test_diagnostics_name_a_sunspec_entry_read_only_or_invalid():
    from ems.diagnostics import diagnose_config_plausibility

    checks = []
    diagnose_config_plausibility(checks, None, {"system": {}, "devices": [ZENDURE, _entry(), _entry(name="Bad", unit_id=300)]})

    by_code = {check["code"]: check for check in checks}
    assert by_code["sunspec_modbus_device_read_only"]["level"] == "ok"
    assert by_code["sunspec_modbus_device_invalid"]["level"] == "error"
    assert "devices.2" in by_code["sunspec_modbus_device_invalid"]["message"]


def test_a_hardware_diagnosis_reads_the_inverter_once_and_lets_go(monkeypatch):
    import ems.sunspec as sunspec
    from ems.diagnostics import diagnose_hardware

    client = _client(inverter_map())
    monkeypatch.setattr(
        sunspec,
        "SunSpecLink",
        lambda host, port: SunSpecLink(host, port, client_factory=lambda *_a, **_k: client),
    )
    checks = []
    diagnose_hardware(checks, {"grid_meter": {"type": "none"}, "devices": [_entry(sn="SN-LEFT-OVER")]})

    by_code = {check["code"]: check for check in checks}
    assert by_code["sunspec_modbus_device_read_ok"]["level"] == "ok"
    assert by_code["sunspec_modbus_device_read_ok"]["details"]["state"] == "mppt"
    assert client.closed
    assert not any(code.startswith("zendure_") for code in by_code)


def test_a_hardware_diagnosis_names_an_inverter_it_cannot_read(monkeypatch):
    import ems.sunspec as sunspec
    from ems.diagnostics import diagnose_hardware

    monkeypatch.setattr(
        sunspec,
        "SunSpecLink",
        lambda host, port: SunSpecLink(host, port, client_factory=lambda *_a, **_k: FakeModbus({}, fail_after=0)),
    )
    checks = []
    diagnose_hardware(checks, {"grid_meter": {"type": "none"}, "devices": [_entry()]})

    assert any(check["code"] == "sunspec_modbus_device_read_failed" and check["level"] == "warning" for check in checks)

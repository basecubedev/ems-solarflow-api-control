# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""An Anker SOLIX battery over its Modbus TCP: the link, the status, the worker that takes control and hands it back, the entries and the gate."""

import socket
import struct
import threading
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from ems import anker
from ems import config as cfg
from ems import device_contract
from ems import runtime_devices
from ems.e3dc_modbus import ModbusError, ModbusExceptionResponse
from ems.mqtt_control.dispatch import WriteDispatchStatus

pytestmark = [pytest.mark.unit, pytest.mark.power_control]

SERIAL = "AZVDMWH1234567890"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _words(value):
    raw = int(value) & 0xFFFFFFFF
    return [raw >> 16, raw & 0xFFFF]


def _registers(*, soc=60, battery=0, port=0, pv=0, third_pv=0, grid=0, mode=0, setpoint=0, plant=1, max_charge=1200, max_discharge=1200,
               charge_limit=100, discharge_limit=5):
    registers = {10000: plant, 10001: 0, 10014: soc, 10064: mode, 60000: charge_limit, 60001: discharge_limit}
    for address, value in ((10002, pv), (10004, third_pv), (10008, battery), (10012, grid), (10036, max_charge), (10038, max_discharge),
                           (10208, port), (10250, 50), (10071, setpoint)):
        registers[address], registers[address + 1] = _words(value)
    for index, word in enumerate(struct.unpack(">12H", SERIAL.encode().ljust(24, b"\0"))):
        registers[10100 + index] = word
    return registers


class FakeLink:
    """The Modbus map of one battery, in memory: answers reads from its registers and records every write."""

    def __init__(self, clock, **values):
        self.clock = clock
        self.registers = _registers(**values)
        self.writes = []
        self.failing = False
        self.refuse_limits = False
        self.mode_lags = False
        self.refuse = set()
        self.closed = False

    def read(self, address, count, function_code):
        if self.failing:
            raise ModbusError("timeout waiting for the Modbus response")
        if address == anker.LIMITS_REGISTER and self.refuse_limits:
            raise ModbusExceptionResponse(function_code, 2)
        return tuple(self.registers.get(at, 0) for at in range(address, address + count))

    def write_mode(self, mode):
        if self.failing or "mode" in self.refuse:
            raise ModbusError("timeout waiting for the Modbus response")
        self.writes.append((self.clock(), "mode", mode))
        if not self.mode_lags:
            self.registers[anker.MODE_REGISTER] = mode
        if "mode answer" in self.refuse:
            raise ModbusError("timeout waiting for the Modbus response")

    def write_setpoint(self, watts):
        if self.failing or "setpoint" in self.refuse:
            raise ModbusExceptionResponse(16, 3)
        self.writes.append((self.clock(), "setpoint", int(watts)))
        self.registers[10071], self.registers[10072] = _words(watts)

    def close(self):
        self.closed = True

    def shut(self):
        self.closed = "shut"

    def sent(self):
        return [(kind, value) for _at, kind, value in self.writes]


def _device(clock, link, *, controlled=True, **settings):
    entry = dict({"name": "A1", "ip": "192.0.2.60"}, **settings)
    return anker.AnkerSolix(cfg.anker_device_settings(entry), link=link, clock=clock, controlled=controlled)


def _run(device, clock, seconds):
    end = clock.now + seconds
    while True:
        wait = device.step()
        if wait > 0:
            if clock.now + wait > end:
                clock.now = end
                return
            clock.now += wait


class ModbusServer:
    """A Modbus TCP device on the loopback with a register map: answers reads and writes, records every request frame."""

    def __init__(self, registers, *, exception_at=None):
        self.registers = dict(registers)
        self.exception_at = exception_at
        self.frames = []
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(4)
        self.port = self.listener.getsockname()[1]
        self.connections = 0
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return
            self.connections += 1
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        with conn:
            while True:
                header = conn.recv(7)
                if len(header) < 7:
                    return
                transaction, _protocol, length, unit = struct.unpack(">HHHB", header)
                pdu = conn.recv(length - 1)
                self.frames.append(header + pdu)
                function, address = pdu[0], struct.unpack(">H", pdu[1:3])[0]
                if self.exception_at == address:
                    body = bytes([unit, function | 0x80, 2])
                elif function in (3, 4):
                    count = struct.unpack(">H", pdu[3:5])[0]
                    values = [self.registers.get(at, 0) for at in range(address, address + count)]
                    body = bytes([unit, function, 2 * count]) + struct.pack(f">{count}H", *values)
                elif function == 6:
                    self.registers[address] = struct.unpack(">H", pdu[3:5])[0]
                    body = bytes([unit]) + pdu[:5]
                else:
                    count = struct.unpack(">H", pdu[3:5])[0]
                    for index, value in enumerate(struct.unpack(f">{count}H", pdu[6:6 + 2 * count])):
                        self.registers[address + index] = value
                    body = bytes([unit]) + pdu[:5]
                conn.sendall(struct.pack(">HHH", transaction, 0, len(body)) + body)

    def close(self):
        self.listener.close()


def test_the_link_writes_the_mode_as_one_word_and_a_negative_setpoint_as_two_words_high_first():
    server = ModbusServer(_registers())
    try:
        link = anker.AnkerModbusLink("127.0.0.1", server.port, timeout=2.0)
        link.write_mode(3)
        link.write_setpoint(-1500)
        assert server.frames[0][7:] == struct.pack(">BHH", 6, 10064, 3)
        assert server.frames[1][7:] == struct.pack(">BHHBHH", 16, 10071, 2, 4, 0xFFFF, 0xFA24)
        assert anker._int32(server.registers[10071], server.registers[10072]) == -1500
        link.close()
    finally:
        server.close()


def test_the_link_refuses_any_other_register_and_an_unknown_mode_before_a_byte_goes_out():
    server = ModbusServer(_registers())
    try:
        link = anker.AnkerModbusLink("127.0.0.1", server.port, timeout=2.0)
        with pytest.raises(ModbusError, match="not a control register"):
            link._write(60000, [10])
        with pytest.raises(ModbusError, match="not a control register"):
            link._write(anker.SETPOINT_REGISTER, [1])
        with pytest.raises(ModbusError, match="not one the device knows"):
            link.write_mode(2)
        assert server.frames == []
        link.close()
    finally:
        server.close()


def test_a_shut_link_opens_no_connection_again():
    server = ModbusServer(_registers())
    try:
        link = anker.AnkerModbusLink("127.0.0.1", server.port, timeout=2.0)
        assert link.read(10014, 1, 4) == (60,)
        link.shut()
        with pytest.raises(ModbusError, match="shut"):
            link.read(10014, 1, 4)
        with pytest.raises(ModbusError, match="shut"):
            link.write_setpoint(0)
        assert server.connections == 1
    finally:
        server.close()


def test_an_exception_answer_keeps_the_connection_and_a_lost_one_is_opened_again_on_the_next_request():
    server = ModbusServer(_registers(), exception_at=anker.LIMITS_REGISTER)
    try:
        link = anker.AnkerModbusLink("127.0.0.1", server.port, timeout=2.0)
        with pytest.raises(ModbusExceptionResponse):
            link.read(anker.LIMITS_REGISTER, 2, 3)
        assert link.read(10014, 1, 4) == (60,)
        assert server.connections == 1
        link._socket.close()
        with pytest.raises(ModbusError):
            link.read(10014, 1, 4)
        assert link._socket is None
        assert link.read(10014, 1, 4) == (60,)
        assert server.connections == 2
        link.close()
    finally:
        server.close()


def test_a_status_reads_with_the_ems_sign_discharge_out_of_the_pack_and_the_port_feeding_the_house():
    clock = Clock()
    reading = anker.read_status(FakeLink(clock, soc=55, battery=420, port=380, pv=150, third_pv=60, grid=-20, mode=3, setpoint=400))
    state = anker.device_state(reading, min_soc=10, max_soc=100, output_limit=400)

    assert (reading.pv_w, reading.battery_w, reading.port_w, reading.mode, reading.setpoint_w) == (210.0, 420.0, 380.0, 3, 400)
    assert (state.soc, state.solar, state.output, state.pack_in, state.pack_out, state.grid_input, state.output_limit) == (55, 210, 380, 420, 0, 0, 400)
    charging = anker.device_state(anker.read_status(FakeLink(clock, battery=-900, port=-950)), min_soc=10, max_soc=100)
    assert (charging.output, charging.pack_out, charging.grid_input, charging.pack_state) == (0, 900, 950, 1)
    assert reading.rated_kwh == 5.0 and (reading.charge_limit_soc, reading.discharge_limit_soc) == (100.0, 5.0)


def test_a_status_without_a_state_of_charge_or_a_plausible_port_power_is_none_and_unknown_limits_are_left_out():
    clock = Clock()
    with pytest.raises(anker.AnkerError, match="state of charge"):
        anker.read_status(FakeLink(clock, soc=120))
    with pytest.raises(anker.AnkerError, match="port power"):
        anker.read_status(FakeLink(clock, port=50000))
    unset = anker.read_status(FakeLink(clock, charge_limit=0, discharge_limit=60))
    assert (unset.charge_limit_soc, unset.discharge_limit_soc) == (None, None)
    refused = FakeLink(clock)
    refused.refuse_limits = True
    assert anker.read_status(refused).charge_limit_soc is None


def test_the_product_code_of_a_serial_number_names_the_battery_and_nothing_else():
    assert anker.product_model("AZVDMWH1234567890") == "Solarbank Max AC"
    assert anker.product_model("AZVDN7M1234567890") == "Solarbank 4 E5000 Pro"
    assert anker.product_model("AZVDNM123456789A") is None
    assert anker.product_model("AZVXXXX1234567890") is None
    assert anker.product_model("") is None and anker.product_model(None) is None


def test_identify_reads_the_serial_number_over_modbus_and_a_refusing_port_is_none():
    server = ModbusServer(_registers())
    try:
        assert anker.identify("127.0.0.1", server.port, timeout=2.0) == ("Solarbank Max AC", SERIAL)
        assert [frame[7] for frame in server.frames] == [4]
    finally:
        server.close()
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    port = closed.getsockname()[1]
    closed.close()
    assert anker.identify("127.0.0.1", port, timeout=0.5) is None


def test_the_first_target_sets_third_party_control_then_the_setpoint_and_later_ones_only_the_setpoint():
    clock = Clock()
    link = FakeLink(clock, mode=1)
    device = _device(clock, link)
    outcomes = []
    device.set_dispatch_observer(outcomes.append)

    _run(device, clock, 1)
    assert device.dispatch_output_limit(300).status is WriteDispatchStatus.QUEUED_LATEST
    _run(device, clock, 3)
    device.dispatch_output_limit(-500)
    _run(device, clock, 3)

    assert link.sent() == [("mode", 3), ("setpoint", 300), ("setpoint", -500)]
    assert [outcome.status for outcome in outcomes] == [WriteDispatchStatus.PUBLISHED, WriteDispatchStatus.PUBLISHED]


def test_a_held_setpoint_is_renewed_and_third_party_control_set_again_once_the_device_reports_another_mode_for_a_while():
    clock = Clock()
    link = FakeLink(clock)
    device = _device(clock, link)
    device.dispatch_output_limit(250)
    _run(device, clock, 1)
    link.registers[anker.MODE_REGISTER] = 0
    _run(device, clock, 18)
    assert link.sent() == [("mode", 3), ("setpoint", 250)]
    _run(device, clock, 13)
    assert link.sent() == [("mode", 3), ("setpoint", 250), ("mode", 3), ("setpoint", 250)]


def test_a_mode_the_device_still_reports_after_the_switch_is_not_set_again_before_it_has_held_twenty_seconds():
    clock = Clock()
    link = FakeLink(clock, mode=1)
    link.mode_lags = True
    device = _device(clock, link)
    device.dispatch_output_limit(300)
    _run(device, clock, 6)
    device.dispatch_output_limit(350)
    _run(device, clock, 10)
    assert link.sent() == [("mode", 3), ("setpoint", 300), ("setpoint", 350)]
    _run(device, clock, 8)
    device.dispatch_output_limit(400)
    _run(device, clock, 3)
    assert link.sent()[3:] == [("mode", 3), ("setpoint", 400)]


def test_a_setpoint_goes_out_as_the_loop_gives_it_the_battery_takes_what_it_can():
    clock = Clock()
    link = FakeLink(clock, max_charge=800, max_discharge=0)
    device = _device(clock, link)
    _run(device, clock, 1)
    device.dispatch_output_limit(-1500)
    _run(device, clock, 3)
    device.dispatch_output_limit(1500)
    _run(device, clock, 3)

    assert link.sent()[1:] == [("setpoint", -1500), ("setpoint", 1500)]


def test_a_battery_switched_to_third_party_control_whose_first_setpoint_failed_is_still_handed_back():
    clock = Clock()
    link = FakeLink(clock, mode=1)
    link.refuse = {"setpoint"}
    device = _device(clock, link)
    device.dispatch_output_limit(300)
    _run(device, clock, 1)
    assert link.sent() == [("mode", 3)]
    device.note_commandable(False)
    link.refuse = set()
    _run(device, clock, 30)
    assert link.sent() == [("mode", 3), ("setpoint", 0), ("mode", 1)]

    stopped = FakeLink(clock, mode=4)
    stopped.refuse = {"setpoint"}
    device = _device(clock, stopped)
    device.dispatch_output_limit(300)
    _run(device, clock, 1)
    stopped.refuse = set()
    device.close(timeout=0)
    assert stopped.sent() == [("mode", 3), ("setpoint", 0), ("mode", 4)]


def test_a_battery_the_ems_never_switched_is_not_written_when_its_waiting_target_is_withdrawn(caplog):
    clock = Clock()
    link = FakeLink(clock, mode=1)
    device = _device(clock, link)
    device.dispatch_output_limit(300)
    device.note_commandable(False)
    with caplog.at_level("INFO"):
        _run(device, clock, 30)
        device.close(timeout=0)

    assert link.writes == []
    assert not [record for record in caplog.records if "event=anker_handed_back" in record.getMessage()]


def test_a_mode_switch_the_device_took_without_answering_counts_and_the_mode_it_was_found_in_is_kept():
    clock = Clock()
    link = FakeLink(clock, mode=1)
    link.refuse = {"mode answer"}
    device = _device(clock, link)
    device.dispatch_output_limit(300)
    _run(device, clock, 1)
    assert link.sent() == [("mode", 3)] and link.registers[anker.MODE_REGISTER] == 3
    link.refuse = set()
    device.dispatch_output_limit(320)
    _run(device, clock, 3)
    assert link.sent() == [("mode", 3), ("mode", 3), ("setpoint", 320)]
    device.note_commandable(False)
    _run(device, clock, 30)
    assert link.sent()[-2:] == [("setpoint", 0), ("mode", 1)]

    lost = FakeLink(clock, mode=6)
    lost.refuse = {"mode answer"}
    device = _device(clock, lost)
    device.dispatch_output_limit(300)
    _run(device, clock, 1)
    lost.refuse = set()
    device.close(timeout=0)
    assert lost.sent() == [("mode", 3), ("setpoint", 0), ("mode", 6)]


def test_what_the_worker_was_still_doing_when_the_ems_stops_writes_nothing_after_the_hand_back():
    clock = Clock()
    link = FakeLink(clock)
    device = _device(clock, link)
    device.dispatch_output_limit(300)
    _run(device, clock, 1)
    device._thread = threading.current_thread()
    device._stopping = True
    device._send(500, None)

    assert link.sent() == [("mode", 3), ("setpoint", 300)]
    device._thread = None
    device.close(timeout=0)
    assert link.sent()[-2:] == [("setpoint", 0), ("mode", 0)]


def test_a_refused_hand_back_is_tried_again_every_ten_seconds():
    clock = Clock()
    link = FakeLink(clock)
    device = _device(clock, link)
    device.dispatch_output_limit(300)
    _run(device, clock, 1)
    link.refuse = {"mode"}
    device.note_commandable(False)
    _run(device, clock, 25)

    attempts = [at for at, kind, value in link.writes if kind == "setpoint" and value == 0]
    assert [round(later - earlier) for earlier, later in zip(attempts, attempts[1:])] == [10, 10]


@pytest.mark.parametrize(("found", "returned"), [(1, 1), (0, 0), (3, 0), (9, 0)])
def test_the_battery_is_handed_back_with_setpoint_zero_to_the_mode_it_was_found_in_or_self_consumption(found, returned):
    clock = Clock()
    link = FakeLink(clock)
    link.registers[anker.MODE_REGISTER] = found
    device = _device(clock, link)
    device.dispatch_output_limit(300)
    _run(device, clock, 1)
    device.note_commandable(False)
    _run(device, clock, 40)

    assert link.sent()[-2:] == [("setpoint", 0), ("mode", returned)]
    assert ("mode", 3) not in link.sent()[-2:]
    assert sum(1 for kind, _value in link.sent() if kind == "setpoint") == 2


def test_a_target_still_waiting_when_the_ems_stops_is_sent_before_the_battery_is_handed_back_and_the_link_closes():
    clock = Clock()
    link = FakeLink(clock)
    device = _device(clock, link)
    device.dispatch_output_limit(-600)
    _run(device, clock, 1)
    device.dispatch_output_limit(0)
    device.close(timeout=0)

    assert link.sent() == [("mode", 3), ("setpoint", -600), ("setpoint", 0), ("setpoint", 0), ("mode", 0)]
    assert link.closed == "shut"


def test_a_battery_that_is_only_read_is_never_written_and_warns_once_when_something_else_controls_it(caplog):
    clock = Clock()
    link = FakeLink(clock, mode=3, setpoint=700)
    device = _device(clock, link, controlled=False)
    assert device.dispatch_output_limit(300).status is WriteDispatchStatus.REJECTED
    with caplog.at_level("WARNING"):
        _run(device, clock, 30)
    device.close(timeout=0)

    assert link.writes == []
    assert sum("event=anker_in_third_party_control" in record.getMessage() for record in caplog.records) == 1


def test_an_unanswered_target_is_failed_to_the_observer_and_tried_again_after_the_gap():
    clock = Clock()
    link = FakeLink(clock)
    device = _device(clock, link)
    outcomes = []
    device.set_dispatch_observer(outcomes.append)
    _run(device, clock, 1)
    link.failing = True
    device.dispatch_output_limit(400)
    _run(device, clock, 1)
    link.failing = False
    device.dispatch_output_limit(450)
    _run(device, clock, 3)

    assert [outcome.status for outcome in outcomes] == [WriteDispatchStatus.FAILED, WriteDispatchStatus.PUBLISHED]
    assert link.sent() == [("mode", 3), ("setpoint", 450)]


def test_what_the_battery_may_do_comes_from_its_own_limits_and_it_is_held_off_grid_or_in_a_fault():
    clock = Clock()
    for plant, reason in ((1, "normal"), (2, "pack_standby"), (4, "pack_standby")):
        link = FakeLink(clock, soc=96, plant=plant, charge_limit=95, discharge_limit=20)
        device = _device(clock, link, min_soc=10, max_soc=100)
        _run(device, clock, 1)
        capabilities = device.capabilities(device.fetch())
        assert capabilities.reason == reason
        assert capabilities.can_charge is False
        assert capabilities.can_discharge is (plant == 1)
        assert capabilities.can_export is (plant == 1)
    low = _device(clock, FakeLink(clock, soc=15, discharge_limit=20), min_soc=10)
    _run(low, clock, 1)
    assert low.capabilities(low.fetch()).can_discharge is False


def test_an_anker_entry_is_never_a_zendure_client_needs_no_serial_and_only_one_that_opts_in_is_controlled():
    read = {"type": "anker_solix", "name": "A1", "ip": "192.0.2.60"}
    controlled = dict(read, name="A2", capabilities={"write_output_limit": True})
    switched_off = dict(controlled, name="A3", enabled=False)
    zendure = {"name": "SF", "ip": "192.0.2.10", "sn": "HOA1"}
    devices = [read, controlled, switched_off, zendure]

    assert cfg.http_control_device_configs(devices) == [zendure]
    assert cfg.anker_control_device_configs(devices) == [controlled]
    assert runtime_devices.is_built(controlled) and not runtime_devices.is_built(read)
    assert anker.build_anker_device_runtime(devices, control_open=True, start=False).names == ["A1"]
    assert anker.build_anker_device_runtime(devices, start=False).names == ["A1", "A2"]
    assert cfg.template_placeholder_paths({"devices": [read]}) == []
    assert cfg.config_control_devices_by_gate({"devices": devices})["anker_local"] == [controlled]


def test_an_entry_needs_a_name_and_an_address_and_takes_the_documented_defaults():
    settings = cfg.anker_device_settings({"name": "A1", "ip": "192.0.2.60", "unit_id": 400})
    assert (settings["port"], settings["unit_id"], settings["poll_seconds"], settings["max_power"], settings["rated_charge_power_w"]) == (502, 247, 5.0, 800.0, 1200)
    assert cfg.anker_device_settings({"name": "A1", "ip": "192.0.2.60", "poll_seconds": 1})["poll_seconds"] == 5.0
    with pytest.raises(ValueError, match="requires an ip"):
        cfg.anker_device_settings({"name": "A1"})


def test_the_anker_gate_is_shut_by_default_and_by_a_simulation_and_opens_only_when_set():
    assert cfg.SYSTEM_DEFAULTS["allow_anker_control_writes"] is False
    assert cfg.SIMULATION_SYSTEM_OVERRIDES["allow_anker_control_writes"] is False
    assert cfg.RELEASE_WRITE_GATE_DEFAULTS["allow_anker_control_writes"] is False
    assert cfg.CONTROL_FLAG_BLOCKING_SIDE["allow_anker_control_writes"] is False
    live = dict(DRY_RUN=False, SIMULATION_MODE=False, ARGS=SimpleNamespace(replay=False))
    with patch.multiple(cfg, ALLOW_ANKER_CONTROL_WRITES=False, ALLOW_HARDWARE_WRITES=True, ALLOW_MARSTEK_CONTROL_WRITES=True, **live):
        assert not cfg.resolve_write_gate(anker.CONTROL_GATE).allowed
    with patch.multiple(cfg, ALLOW_ANKER_CONTROL_WRITES=True, ALLOW_HARDWARE_WRITES=False, **live):
        assert cfg.resolve_write_gate(anker.CONTROL_GATE).allowed
    with patch.multiple(cfg, ALLOW_ANKER_CONTROL_WRITES=True, DRY_RUN=True, SIMULATION_MODE=False, ARGS=SimpleNamespace(replay=False)):
        assert not cfg.resolve_write_gate(anker.CONTROL_GATE).allowed


def test_with_the_gate_shut_an_entry_that_opts_in_is_only_read():
    entry = {"type": "anker_solix", "name": "A1", "ip": "192.0.2.60", "capabilities": {"write_output_limit": True}}

    with patch.object(cfg, "ALLOW_ANKER_CONTROL_WRITES", False):
        assert cfg.anker_controller_configs([entry]) == []
    with patch.object(cfg, "ALLOW_ANKER_CONTROL_WRITES", True):
        assert cfg.anker_controller_configs([entry]) == [entry]
    assert anker.build_anker_device_runtime([entry], control_open=False, start=False).names == ["A1"]
    assert anker.build_anker_device_runtime([entry], control_open=True, start=False) is None


def test_an_anker_battery_has_the_device_contract_of_another_family():
    import ast
    import inspect

    members = {name for klass in anker.AnkerSolix.__mro__ for name in vars(klass)}
    for klass in anker.AnkerSolix.__mro__[:-1]:
        for node in ast.walk(ast.parse(inspect.getsource(klass))):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self" and isinstance(node.ctx, ast.Store):
                members.add(node.attr)
    assert [name for name in device_contract.CONTRACT_ATTRIBUTES if name not in members] == []
    assert [name for name in device_contract.CONTRACT_METHODS + device_contract.OTHER_FAMILY_METHODS if not callable(getattr(anker.AnkerSolix, name, None))] == []
    assert not device_contract.is_zendure(anker.AnkerSolix)
    assert anker.AnkerSolix.family == "anker" and anker.AnkerSolix.supports_state_reconciliation is False


def test_hardware_diagnose_reads_an_anker_entry_over_modbus_and_never_as_a_zendure_device():
    from ems import diagnostics

    server = ModbusServer(_registers())
    checks = []
    config = {"grid_meter": {"type": "shelly", "ip": "127.0.0.1"},
              "devices": [{"type": "anker_solix", "name": "A1", "ip": "127.0.0.1", "port": server.port}]}
    try:
        with patch.object(diagnostics, "fetch_grid_meter_probe", return_value=None, create=True):
            diagnostics.diagnose_hardware(checks, config)
    finally:
        server.close()
    codes = [check.get("code") for check in checks]
    assert "anker_device_reachable" in codes
    assert not [code for code in codes if code and code.startswith("zendure_device")]
    assert all(frame[7] in (3, 4) for frame in server.frames)

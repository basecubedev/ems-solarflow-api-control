# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A Marstek Venus is read and, behind its own write gate, controlled over the Marstek Local API, paced so it is not asked too often."""

import json
import socket
import threading
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from ems import config as cfg
from ems import device_contract
from ems import marstek
from ems import runtime_devices
from ems.mqtt_control.dispatch import WriteDispatchStatus

pytestmark = [pytest.mark.unit, pytest.mark.power_control]


class Clock:
    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(round(seconds, 3))
        self.now += seconds


class FakeApi:
    """The Local API of one battery, in memory: answers by method and records every request."""

    def __init__(self, clock, *, soc=60, bat_power=0, ongrid_power=0, pv_power=0, charg_flag=True, dischrg_flag=True):
        self.clock = clock
        self.calls = []
        self.status = {"id": 0, "bat_soc": soc, "bat_cap": 5120, "pv_power": pv_power, "ongrid_power": ongrid_power, "bat_power": bat_power}
        self.battery = {"id": 0, "soc": soc, "charg_flag": charg_flag, "dischrg_flag": dischrg_flag, "bat_temp": 21.5}
        self.failing = False
        self.set_result = True

    def call(self, method, params):
        self.calls.append((round(self.clock(), 3), method, params))
        if self.failing:
            raise marstek.MarstekError(f"{method}: no answer within 2 s")
        if method == "ES.GetStatus":
            return dict(self.status)
        if method == "Bat.GetStatus":
            return dict(self.battery)
        if method == "ES.SetMode":
            return {"id": 0, "set_result": self.set_result}
        raise marstek.MarstekError(f"{method}: error -32601 Method not found")

    def close(self):
        return None

    def methods(self):
        return [method for _at, method, _params in self.calls]


def _device(clock, api, *, controlled=True, **settings):
    entry = dict({"name": "M1", "host": "192.0.2.50"}, **settings)
    return marstek.MarstekVenus(dict(cfg.marstek_device_settings(entry), **settings), udp=api, clock=clock, controlled=controlled)


class Server:
    """A Marstek battery on the loopback: answers each request once, or not at all when told to stay silent."""

    def __init__(self, answer):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.answer = answer
        self.requests = []
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while True:
            try:
                data, sender = self.sock.recvfrom(65535)
            except OSError:
                return
            request = json.loads(data)
            self.requests.append(request)
            for reply in self.answer(request):
                self.sock.sendto(reply if isinstance(reply, bytes) else json.dumps(reply).encode(), sender)

    def close(self):
        self.sock.close()


def test_a_request_is_answered_by_the_reply_that_carries_its_id_and_noise_is_ignored():
    def answer(request):
        return [b"not json", {"id": request["id"] + 7, "result": {"bat_soc": 1}}, {"id": request["id"], "src": "VenusE-x", "result": {"bat_soc": 77}}]

    server = Server(answer)
    try:
        udp = marstek.MarstekUdp("127.0.0.1", server.port, timeout=2.0, gap=0.0)
        assert udp.call("ES.GetStatus", {"id": 0}) == {"bat_soc": 77}
        assert server.requests[0]["method"] == "ES.GetStatus" and server.requests[0]["params"] == {"id": 0}
        udp.close()
    finally:
        server.close()


def test_an_error_reply_and_a_silent_device_are_each_a_marstek_error():
    def answer(request):
        if request["method"] == "Silent.Method":
            return []
        return [{"id": request["id"], "error": {"code": -32601, "message": "Method not found"}}]

    server = Server(answer)
    try:
        udp = marstek.MarstekUdp("127.0.0.1", server.port, timeout=0.3, gap=0.0)
        with pytest.raises(marstek.MarstekError, match="-32601 Method not found"):
            udp.call("Nope.Method", {})
        with pytest.raises(marstek.MarstekError, match="no answer"):
            udp.call("Silent.Method", {})
        udp.close()
    finally:
        server.close()


def test_two_requests_to_one_device_are_never_closer_than_the_gap():
    clock = Clock()

    class Socket:
        def __init__(self, *_args):
            self.sent = []

        def bind(self, _address):
            return None

        def sendto(self, payload, _address):
            self.sent.append(json.loads(payload))

        def settimeout(self, _seconds):
            return None

        def recvfrom(self, _size):
            return json.dumps({"id": self.sent[-1]["id"], "result": {}}).encode(), ("192.0.2.50", 30000)

        def close(self):
            return None

    udp = marstek.MarstekUdp("192.0.2.50", socket_factory=Socket, clock=clock, sleep=clock.sleep)
    udp.call("ES.GetStatus", {"id": 0})
    clock.now += 0.25
    udp.call("Bat.GetStatus", {"id": 0})

    assert clock.sleeps == [0.75]


def test_a_status_reads_as_the_ems_states_it_charging_positive_into_the_pack_and_feeding_out_of_the_grid_side():
    clock = Clock()
    charging = FakeApi(clock, soc=55, bat_power=400, ongrid_power=450, pv_power=0)
    device = _device(clock, charging)
    device.step()
    state = device.fetch()
    assert (state.soc, state.pack_out, state.pack_in, state.output, state.grid_input) == (55, 400, 0, 0, 450)

    feeding = FakeApi(clock, soc=80, bat_power=-600, ongrid_power=-580, pv_power=0)
    device = _device(clock, feeding)
    device.step()
    state = device.fetch()
    assert (state.pack_out, state.pack_in, state.output, state.grid_input) == (0, 600, 580, 0)
    assert charging.methods() == ["ES.GetStatus", "Bat.GetStatus"]


def test_the_status_is_read_every_poll_and_given_up_after_three_unanswered_polls():
    clock = Clock()
    api = FakeApi(clock)
    device = _device(clock, api, poll_seconds=30)
    device.step()
    assert device.fetch() is not None
    clock.now += 29
    assert device.step() == pytest.approx(1.0)
    clock.now += 1
    device.step()
    assert api.methods().count("ES.GetStatus") == 2
    api.failing = True
    for _ in range(4):
        clock.now += device.step() or 1
    clock.now += 91
    assert device.fetch() is None
    assert device.poll_seconds == 30


def test_a_poll_never_comes_closer_than_thirty_seconds_whatever_is_configured():
    assert _device(Clock(), FakeApi(Clock()), poll_seconds=2).poll_seconds == marstek.MIN_POLL_SECONDS == 30
    assert marstek.DEFAULT_POLL_SECONDS == 60


def test_a_target_goes_out_as_passive_mode_with_its_sign_and_a_countdown_and_is_published_to_the_observer():
    clock = Clock()
    api = FakeApi(clock)
    device = _device(clock, api)
    seen = []
    device.set_dispatch_observer(seen.append)
    device.step()

    queued = device.dispatch_output_limit(-700)
    assert queued.status is WriteDispatchStatus.QUEUED_LATEST and queued.target_w == -700
    assert device.charge_commanded
    device.step()

    set_mode = [params for _at, method, params in api.calls if method == "ES.SetMode"]
    assert set_mode == [{"id": 0, "config": {"mode": "Passive", "passive_cfg": {"power": -700, "cd_time": marstek.COUNTDOWN_SECONDS}}}]
    assert [(result.status, result.target_w, result.correlation_id) for result in seen] == [(WriteDispatchStatus.PUBLISHED, -700, queued.correlation_id)]


def test_targets_are_sent_at_most_every_ten_seconds_the_newest_one_wins_and_a_held_target_is_renewed_before_its_countdown_ends():
    clock = Clock()
    api = FakeApi(clock)
    device = _device(clock, api)
    device.step()
    device.dispatch_output_limit(300)
    device.step()
    clock.now += 2
    device.dispatch_output_limit(350)
    device.dispatch_output_limit(420)
    assert device.step() == pytest.approx(marstek.MIN_WRITE_GAP_SECONDS - 2)
    clock.now += marstek.MIN_WRITE_GAP_SECONDS - 2
    device.step()
    clock.now += marstek.KEEPALIVE_SECONDS
    device.step()
    device.step()
    polls = [at for at, method, _params in api.calls if method == "ES.GetStatus"]
    assert min(later - earlier for earlier, later in zip(polls, polls[1:])) >= marstek.MIN_POLL_SECONDS

    sent = [(at, params["config"]["passive_cfg"]["power"]) for at, method, params in api.calls if method == "ES.SetMode"]
    assert [power for _at, power in sent] == [300, 420, 420]
    assert sent[1][0] - sent[0][0] >= marstek.MIN_WRITE_GAP_SECONDS
    assert marstek.KEEPALIVE_SECONDS < marstek.COUNTDOWN_SECONDS


def test_a_refused_or_unanswered_target_is_failed_to_the_observer_and_retried_with_the_next_target():
    clock = Clock()
    api = FakeApi(clock)
    api.set_result = False
    device = _device(clock, api)
    seen = []
    device.set_dispatch_observer(seen.append)
    device.step()
    device.dispatch_output_limit(200)
    device.step()

    assert [result.status for result in seen] == [WriteDispatchStatus.FAILED]
    assert not device.charge_commanded
    device.dispatch_output_limit(250)
    assert device.step() == pytest.approx(marstek.MIN_WRITE_GAP_SECONDS)
    api.set_result = True
    clock.now += marstek.MIN_WRITE_GAP_SECONDS
    device.step()
    assert [result.status for result in seen] == [WriteDispatchStatus.FAILED, WriteDispatchStatus.PUBLISHED]
    assert device.fetch().output_limit == 250


def test_a_battery_that_is_only_read_is_never_sent_a_mode():
    clock = Clock()
    api = FakeApi(clock)
    device = _device(clock, api, controlled=False)
    device.step()
    result = device.dispatch_output_limit(500)
    clock.now += 100
    device.step()

    assert result.status is WriteDispatchStatus.REJECTED
    assert "ES.SetMode" not in api.methods()


def test_what_the_battery_may_do_comes_from_its_own_flags_and_its_limits():
    clock = Clock()
    api = FakeApi(clock, soc=50, charg_flag=False, dischrg_flag=True)
    device = _device(clock, api, min_soc=10, max_soc=100)
    device.step()
    capability = device.capabilities(device.fetch())
    assert (capability.can_charge, capability.can_discharge, capability.can_ac_charge) == (False, True, False)
    assert capability.reason == "charge_inhibit"
    assert device.charge_profile().supports_operation("charge") is True


def test_a_marstek_entry_is_never_a_zendure_client_and_only_one_that_opts_in_is_controlled():
    read = {"type": "marstek_venus", "name": "M1", "ip": "192.0.2.50"}
    controlled = dict(read, name="M2", capabilities={"write_output_limit": True})
    switched_off = dict(controlled, name="M3", enabled=False)
    zendure = {"name": "SF", "ip": "192.0.2.10", "sn": "HOA1"}
    devices = [read, controlled, switched_off, zendure]

    assert cfg.http_control_device_configs(devices) == [zendure]
    assert cfg.marstek_control_device_configs(devices) == [controlled]
    assert runtime_devices.is_built(controlled) and not runtime_devices.is_built(read)
    assert marstek.build_marstek_device_runtime(devices, control_open=True, start=False).names == ["M1"]
    assert marstek.build_marstek_device_runtime(devices, start=False).names == ["M1", "M2"]


def test_an_entry_needs_a_name_and_an_address_and_takes_the_documented_defaults():
    settings = cfg.marstek_device_settings({"name": "M1", "ip": "192.0.2.50"})
    assert (settings["port"], settings["poll_seconds"], settings["max_power"], settings["rated_charge_power_w"]) == (30000, 60.0, 800.0, 2500)
    with pytest.raises(ValueError, match="requires an ip"):
        cfg.marstek_device_settings({"name": "M1"})


def test_the_marstek_gate_is_shut_by_default_and_by_a_simulation_and_opens_only_when_set():
    assert cfg.SYSTEM_DEFAULTS["allow_marstek_control_writes"] is False
    assert cfg.SIMULATION_SYSTEM_OVERRIDES["allow_marstek_control_writes"] is False
    assert cfg.CONTROL_FLAG_BLOCKING_SIDE["allow_marstek_control_writes"] is False
    live = dict(DRY_RUN=False, SIMULATION_MODE=False, ARGS=SimpleNamespace(replay=False))
    with patch.multiple(cfg, ALLOW_MARSTEK_CONTROL_WRITES=False, ALLOW_HARDWARE_WRITES=True, **live):
        assert not cfg.resolve_write_gate(marstek.CONTROL_GATE).allowed
    with patch.multiple(cfg, ALLOW_MARSTEK_CONTROL_WRITES=True, ALLOW_HARDWARE_WRITES=False, **live):
        assert cfg.resolve_write_gate(marstek.CONTROL_GATE).allowed
    with patch.multiple(cfg, ALLOW_MARSTEK_CONTROL_WRITES=True, DRY_RUN=True, SIMULATION_MODE=False, ARGS=SimpleNamespace(replay=False)):
        assert not cfg.resolve_write_gate(marstek.CONTROL_GATE).allowed


def test_a_marstek_battery_has_the_device_contract_of_another_family():
    import ast
    import inspect

    members = {name for klass in marstek.MarstekVenus.__mro__ for name in vars(klass)}
    for klass in marstek.MarstekVenus.__mro__[:-1]:
        for node in ast.walk(ast.parse(inspect.getsource(klass))):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self" and isinstance(node.ctx, ast.Store):
                members.add(node.attr)
    assert [name for name in device_contract.CONTRACT_ATTRIBUTES if name not in members] == []
    assert [name for name in device_contract.CONTRACT_METHODS + device_contract.OTHER_FAMILY_METHODS if not callable(getattr(marstek.MarstekVenus, name, None))] == []
    assert not device_contract.is_zendure(marstek.MarstekVenus)


def test_a_marstek_entry_is_reached_by_its_address_alone_and_needs_no_serial():
    config = {"devices": [{"type": "marstek_venus", "name": "M1", "ip": "192.0.2.50"}]}

    assert cfg.template_placeholder_paths(config) == []
    assert cfg.template_placeholder_paths({"devices": [{"type": "marstek_venus", "name": "M1"}]}) == ["devices[0].ip"]


def test_a_target_still_waiting_when_the_ems_stops_is_sent_before_the_socket_closes():
    clock = Clock()
    api = FakeApi(clock)
    device = _device(clock, api)
    device.step()
    device.dispatch_output_limit(-500)
    device.step()
    clock.now += 1
    device.dispatch_output_limit(0)
    device.close()

    assert [params["config"].get("passive_cfg", {}).get("power", params["config"]["mode"]) for _at, method, params in api.calls if method == "ES.SetMode"] == [-500, 0, "Auto"]


def test_a_battery_the_ems_may_no_longer_command_is_handed_back_to_auto_once_and_renewed_no_more():
    clock = Clock()
    api = FakeApi(clock)
    device = _device(clock, api)
    device.step()
    device.dispatch_output_limit(400)
    device.step()
    device.note_commandable(False)
    device.step()
    for _ in range(4):
        clock.now += marstek.KEEPALIVE_SECONDS
        device.step()
    device.note_commandable(True)
    device.dispatch_output_limit(300)
    device.step()

    modes = [params["config"]["mode"] for _at, method, params in api.calls if method == "ES.SetMode"]
    assert modes == ["Passive", "Auto", "Passive"]
    assert device.fetch().output_limit == 300


def test_a_battery_never_commanded_is_not_switched_to_auto_and_a_released_charge_keeps_a_new_one_waiting():
    clock = Clock()
    api = FakeApi(clock)
    idle = _device(clock, api)
    idle.step()
    idle.note_commandable(False)
    idle.step()
    idle.close()
    assert "ES.SetMode" not in api.methods()

    device = _device(clock, FakeApi(clock))
    device.step()
    device.dispatch_output_limit(-300)
    device.release_charge_record()
    assert device.charge_commanded


def test_with_the_gate_shut_an_entry_that_opts_in_is_only_read():
    entry = {"type": "marstek_venus", "name": "M1", "ip": "192.0.2.50", "capabilities": {"write_output_limit": True}}

    with patch.object(cfg, "ALLOW_MARSTEK_CONTROL_WRITES", False):
        assert cfg.marstek_controller_configs([entry]) == []
    with patch.object(cfg, "ALLOW_MARSTEK_CONTROL_WRITES", True):
        assert cfg.marstek_controller_configs([entry]) == [entry]
    assert marstek.build_marstek_device_runtime([entry], control_open=False, start=False).names == ["M1"]
    assert marstek.build_marstek_device_runtime([entry], control_open=True, start=False) is None


def test_hardware_diagnose_asks_a_marstek_entry_its_local_api_and_never_reads_it_as_a_zendure_device():
    from ems import diagnostics

    closed = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    closed.bind(("127.0.0.1", 0))
    port = closed.getsockname()[1]
    closed.close()
    checks = []
    config = {"grid_meter": {"type": "shelly", "ip": "127.0.0.1"}, "devices": [{"type": "marstek_venus", "name": "M1", "ip": "127.0.0.1", "port": port}]}
    with patch.object(diagnostics, "fetch_grid_meter_probe", return_value=None, create=True):
        diagnostics.diagnose_hardware(checks, config)
    codes = [check.get("code") for check in checks]
    assert "marstek_device_unreachable" in codes
    assert not [code for code in codes if code and code.startswith("zendure_device")]


def test_a_hand_back_the_battery_refuses_is_retried_every_ten_seconds_and_nothing_else_goes_out_meanwhile():
    clock = Clock()
    api = FakeApi(clock)
    device = _device(clock, api)
    device.step()
    device.dispatch_output_limit(400)
    device.step()
    api.set_result = False
    device.note_commandable(False)
    device.step()
    assert device.step() == pytest.approx(marstek.MIN_WRITE_GAP_SECONDS)
    clock.now += marstek.KEEPALIVE_SECONDS
    device.step()
    api.set_result = True
    clock.now += marstek.MIN_WRITE_GAP_SECONDS
    device.step()

    modes = [params["config"]["mode"] for _at, method, params in api.calls if method == "ES.SetMode"]
    assert modes == ["Passive", "Auto", "Auto", "Auto"]


def test_a_battery_switched_off_mid_charge_is_handed_back_and_the_charge_end_the_loop_sends_is_withheld():
    clock = Clock()
    api = FakeApi(clock)
    device = _device(clock, api)
    device.step()
    device.dispatch_output_limit(-500)
    device.step()
    device.note_commandable(False)
    assert device.dispatch_output_limit(0).status is WriteDispatchStatus.WITHHELD
    for _ in range(6):
        clock.now += marstek.KEEPALIVE_SECONDS
        device.step()
        device.step()

    assert [params["config"]["mode"] for _at, method, params in api.calls if method == "ES.SetMode"] == ["Passive", "Auto"]
    assert not device.charge_commanded

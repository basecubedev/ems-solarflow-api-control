# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Grid power from a SunSpec meter model, and a PV inverter's models, read over Modbus TCP.

A SunSpec device marks its register map with ``SunS`` at one of three base
addresses and chains its models after it, each as id, length and points. The
meter models 201 to 204 carry the total real power ``W`` as an int16 with a
scale factor, the models 211 to 214 as a float32; the inverter models 101 to
103 carry AC power, lifetime energy, DC power, temperature and operating state
with scale factors, 111 to 113 the same as float32; model 160 lists each MPPT
input's DC power. The offsets are those of the SunSpec model definitions. The
models are looked up once per connection, and the client underneath can only
read.

A SolarEdge inverter accepts a single Modbus leader, so every role that reads
one address and port, its meter, its inverter and the followers behind it at
other unit IDs, reads over one :class:`SunSpecLink`.
"""

import math
import struct
import threading
from dataclasses import dataclass

from ems.e3dc_modbus import (
    READ_HOLDING_REGISTERS,
    ModbusError,
    ModbusExceptionResponse,
    ReadOnlyModbusTcpClient,
    decode_string,
)
from ems.modbus_meters import ModbusTcpMeter

SUNSPEC_BASES = (40000, 0, 50000)
SUNSPEC_MARKER = (0x5375, 0x6E53)
END_OF_MODELS = 0xFFFF
INT_METER_MODELS = frozenset({201, 202, 203, 204})
FLOAT_METER_MODELS = frozenset({211, 212, 213, 214})
INT_W_OFFSET = 18
INT_W_SF_OFFSET = 22
FLOAT_W_OFFSET = 28
NOT_IMPLEMENTED_INT16 = 0x8000
NOT_IMPLEMENTED_UINT16 = 0xFFFF
MAX_MODELS = 64
COMMON_MODEL_ID = 1
COMMON_MODEL_REGISTERS = 68
INT_INVERTER_MODELS = frozenset({101, 102, 103})
FLOAT_INVERTER_MODELS = frozenset({111, 112, 113})
INT_INVERTER_POINTS = 50
FLOAT_INVERTER_POINTS = 60
MPPT_MODEL = 160
MPPT_FIXED_POINTS = 8
MPPT_MODULE_POINTS = 20
STORAGE_MODULE_PREFIXES = ("stcha", "stdischa")
INVERTER_STATES = {
    1: "off",
    2: "sleeping",
    3: "starting",
    4: "mppt",
    5: "throttled",
    6: "shutting_down",
    7: "fault",
    8: "standby",
}
RESTING_STATES = frozenset({"off", "sleeping", "standby"})
PLAUSIBLE_POWER_W = (-1_000_000.0, 1_000_000.0)
PLAUSIBLE_TEMPERATURE_C = (-50.0, 150.0)


class SunSpecError(ValueError):
    """The device does not serve a usable SunSpec meter."""


@dataclass(frozen=True)
class MeterModel:
    model_id: int
    address: int


def _signed(register):
    return register - 0x10000 if register & 0x8000 else register


def _marker_base(client):
    for base in SUNSPEC_BASES:
        try:
            marker = tuple(client.read_registers(base, 2))
        except ModbusExceptionResponse:
            continue
        if marker == SUNSPEC_MARKER:
            return base
    raise SunSpecError("no SunSpec device answers at this unit ID: no 'SunS' at register 40000, 0 or 50000")


def _models(client):
    """``(model_id, address, length)`` of each model in the device's SunSpec chain, in order."""

    address = _marker_base(client) + 2
    for _ in range(MAX_MODELS):
        model_id, length = client.read_registers(address, 2)
        if model_id == END_OF_MODELS:
            return
        yield model_id, address, length
        address += 2 + length
        if address > 0xFFFF - 1:
            return


def chain_models(client):
    """``(model_id, address, length)`` of every model in the device's SunSpec chain."""

    return list(_models(client))


def serves_meter(models):
    """Whether a chain :func:`chain_models` read carries a meter model."""

    return any(model_id in INT_METER_MODELS or model_id in FLOAT_METER_MODELS for model_id, _address, _length in models)


def serves_inverter(models):
    """Whether a chain :func:`chain_models` read carries an inverter model."""

    return any(model_id in INT_INVERTER_MODELS or model_id in FLOAT_INVERTER_MODELS for model_id, _address, _length in models)


def locate_meter(client):
    """The first meter model in the device's SunSpec chain."""

    for model_id, address, _length in _models(client):
        if model_id in INT_METER_MODELS or model_id in FLOAT_METER_MODELS:
            return MeterModel(model_id, address)
    raise SunSpecError("this SunSpec device carries no meter model (201 to 204, 211 to 214) at this unit ID")


@dataclass(frozen=True)
class InverterModels:
    """Where a device's inverter model sits, and its MPPT model where it carries one."""

    model_id: int
    address: int
    mppt_address: int | None = None
    mppt_length: int | None = None


def locate_inverter(client):
    """The first inverter model in the device's SunSpec chain and its MPPT model, if any."""

    inverter = None
    mppt = (None, None)
    for model_id, address, length in _models(client):
        if inverter is None and (model_id in INT_INVERTER_MODELS or model_id in FLOAT_INVERTER_MODELS):
            inverter = (model_id, address)
        elif model_id == MPPT_MODEL and mppt[0] is None:
            mppt = (address, length)
    if inverter is None:
        raise SunSpecError("this SunSpec device carries no inverter model (101 to 103, 111 to 113) at this unit ID")
    return InverterModels(inverter[0], inverter[1], *mppt)


@dataclass(frozen=True)
class InverterReading:
    """One read of a PV inverter's SunSpec models.

    ``solar_w`` is the PV power: the MPPT inputs' sum where model 160 lists
    them, else the inverter's DC power, ``None`` where it reports neither.
    ``pv_inputs_w`` holds one value per PV input model 160 lists, ``None`` for
    one it does not report; inputs a hybrid inverter names as storage
    (``StCha``, ``StDisCha``) are not PV and are left out.
    """

    output_w: float
    solar_w: float | None
    pv_inputs_w: tuple
    energy_wh: float | None
    state: str | None
    temperature_c: float | None


def _scaled(value, scale, *, signed=True, missing=NOT_IMPLEMENTED_INT16):
    if value == missing or scale == NOT_IMPLEMENTED_INT16:
        return None
    scale = _signed(scale)
    if not -10 <= scale <= 10:
        return None
    return (_signed(value) if signed else value) * 10.0 ** scale


def _float(registers, offset):
    value = struct.unpack(">f", struct.pack(">HH", registers[offset], registers[offset + 1]))[0]
    return value if math.isfinite(value) else None


def _plausible_power(value):
    low, high = PLAUSIBLE_POWER_W
    return value if value is not None and low <= value <= high else None


def _read_points(client, address, count):
    registers = []
    while len(registers) < count:
        chunk = min(count - len(registers), 125)
        registers.extend(client.read_registers(address + len(registers), chunk))
    return registers


def _temperature(*readings):
    """The first temperature an inverter reports: its heat sink, else its cabinet.

    SolarEdge publishes only the heat sink and leaves the cabinet at 0; a 0
    therefore counts as not reported, which costs a genuine 0 °C.
    """

    low, high = PLAUSIBLE_TEMPERATURE_C
    for value in readings:
        if value is not None and value != 0 and low <= value <= high:
            return value
    return None


def _inverter_points(client, models):
    if models.model_id in INT_INVERTER_MODELS:
        points = _read_points(client, models.address + 2, INT_INVERTER_POINTS)
        energy_raw = (points[22] << 16) | points[23]
        return {
            "output_w": _scaled(points[12], points[13]),
            "energy_wh": None if energy_raw == 0 else _scaled(energy_raw, points[24], signed=False, missing=None),
            "dc_w": _scaled(points[29], points[30]),
            "temperature_c": _temperature(_scaled(points[32], points[35]), _scaled(points[31], points[35])),
            "state": points[36],
        }
    points = _read_points(client, models.address + 2, FLOAT_INVERTER_POINTS)
    return {
        "output_w": _float(points, 20),
        "energy_wh": _float(points, 30),
        "dc_w": _float(points, 36),
        "temperature_c": _temperature(_float(points, 40), _float(points, 38)),
        "state": points[46],
    }


def _mppt_inputs(client, models):
    if models.mppt_address is None or not models.mppt_length or models.mppt_length < MPPT_FIXED_POINTS:
        return None
    points = _read_points(client, models.mppt_address + 2, models.mppt_length)
    count = points[6]
    if count == NOT_IMPLEMENTED_UINT16 or count == 0:
        return None
    if MPPT_FIXED_POINTS + count * MPPT_MODULE_POINTS > len(points):
        return None
    inputs = []
    for index in range(count):
        module = points[MPPT_FIXED_POINTS + index * MPPT_MODULE_POINTS:][:MPPT_MODULE_POINTS]
        label = decode_string(module[1:9]).strip().lower()
        if label.startswith(STORAGE_MODULE_PREFIXES):
            continue
        inputs.append(_plausible_power(_scaled(module[11], points[2], signed=False, missing=NOT_IMPLEMENTED_UINT16)))
    return tuple(inputs) if inputs else None


def read_inverter(client, models):
    """One reading of the inverter ``models`` name.

    An inverter at rest (off, sleeping, standby) that leaves its AC power
    unreported produces 0 W; one that runs without reporting it is refused.
    """

    points = _inverter_points(client, models)
    state = INVERTER_STATES.get(points["state"])
    output_w = _plausible_power(points["output_w"])
    if output_w is None:
        if state not in RESTING_STATES:
            raise SunSpecError(f"inverter model {models.model_id} does not report its AC power")
        output_w = 0.0
    pv_inputs = _mppt_inputs(client, models)
    if pv_inputs is not None:
        reported = [value for value in pv_inputs if value is not None]
        solar_w = float(sum(reported)) if reported else None
    else:
        pv_inputs = ()
        solar_w = _plausible_power(points["dc_w"])
    if solar_w is None and state in RESTING_STATES:
        solar_w = 0.0
    energy = points["energy_wh"]
    return InverterReading(
        output_w=float(output_w),
        solar_w=None if solar_w is None else float(solar_w),
        pv_inputs_w=pv_inputs,
        energy_wh=energy if energy is not None and energy >= 0 else None,
        state=state,
        temperature_c=points["temperature_c"],
    )


def read_common(client):
    """Manufacturer, model and serial number the device's SunSpec common model names."""

    registers = client.read_registers(_marker_base(client) + 2, COMMON_MODEL_REGISTERS)
    if registers[0] != COMMON_MODEL_ID:
        raise SunSpecError("the SunSpec chain does not start with the common model")
    return decode_string(registers[2:18]), decode_string(registers[18:34]), decode_string(registers[50:66])


def read_meter_power(client, model):
    """Total real power in W, as the meter model reports it."""

    if model.model_id in INT_METER_MODELS:
        registers = client.read_registers(model.address + INT_W_OFFSET, INT_W_SF_OFFSET - INT_W_OFFSET + 1)
        power, scale = registers[0], registers[-1]
        if NOT_IMPLEMENTED_INT16 in (power, scale):
            raise SunSpecError(f"meter model {model.model_id} does not report its total real power")
        scale = _signed(scale)
        if not -10 <= scale <= 10:
            raise SunSpecError(f"meter model {model.model_id} reports an implausible scale factor {scale}")
        return _signed(power) * 10.0 ** scale
    high, low = client.read_registers(model.address + FLOAT_W_OFFSET, 2)
    power = struct.unpack(">f", struct.pack(">HH", high, low))[0]
    if not math.isfinite(power):
        raise SunSpecError(f"meter model {model.model_id} does not report its total real power")
    return power


class SunSpecLinkBusy(ModbusError):
    """Another role's request held the shared connection for longer than the timeout."""


class SunSpecLink:
    """The one Modbus TCP connection to a SunSpec address and port, for every role that reads it.

    Each request names its unit ID and waits for the one before it, at most
    the timeout; one that cannot get the connection by then fails as busy and
    leaves the connection as it is. A Modbus exception answers in a frame of
    its own and leaves the connection in step, so it is passed on and the
    connection kept: a follower that is not there costs the leader and the
    meter nothing. A request that fails on the connection itself drops it, and
    the next request opens it again. The client underneath can only read.
    """

    def __init__(self, host, port, *, timeout=3.0, client_factory=ReadOnlyModbusTcpClient):
        self.host = str(host).strip()
        self.port = int(port)
        self.timeout = float(timeout)
        self._client_factory = client_factory
        self._client = None
        self._lock = threading.Lock()

    def unit(self, unit_id):
        """A client that reads one unit ID over this link."""

        return _LinkedClient(self, int(unit_id))

    def client(self, *_args, unit_id=1, **_kwargs):
        """A client that reads over this link, as a meter's ``client_factory`` hands one out."""

        return self.unit(unit_id)

    def read_registers(self, address, count, unit_id, function_code=READ_HOLDING_REGISTERS):
        if not self._lock.acquire(timeout=self.timeout):
            raise SunSpecLinkBusy(f"the Modbus connection to {self.host}:{self.port} stays busy")
        try:
            if self._client is None:
                client = self._client_factory(self.host, port=self.port, unit_id=unit_id, timeout=self.timeout)
                client.connect()
                self._client = client
            try:
                return self._client.read_registers(address, count, function_code=function_code, unit_id=unit_id)
            except ModbusExceptionResponse:
                raise
            except Exception:
                self._drop()
                raise
        finally:
            self._lock.release()

    def close(self):
        with self._lock:
            self._drop()

    def _drop(self):
        client, self._client = self._client, None
        if client is not None:
            client.close()


class _LinkedClient:
    """One unit ID read over a shared link.

    Its ``close`` leaves the link alone: a request that failed on the
    connection has dropped it already, a busy one must not drop a connection
    another role is using, and :meth:`SunSpecLinks.close` closes it at the end.
    """

    def __init__(self, link, unit_id):
        self._link = link
        self.unit_id = unit_id

    @property
    def link(self):
        return self._link

    def connect(self):
        return None

    def read_registers(self, address, count, function_code=READ_HOLDING_REGISTERS, unit_id=None):
        return self._link.read_registers(
            address, count, unit_id=self.unit_id if unit_id is None else unit_id, function_code=function_code
        )

    def close(self):
        return None


class SunSpecLinks:
    """One :class:`SunSpecLink` per SunSpec address and port, shared by every role that reads it.

    The address is compared as written, without case: a host name and the IP
    address it resolves to are two links, so name a device alike in each entry.
    """

    def __init__(self, link_factory=SunSpecLink):
        self._factory = link_factory
        self._links = {}
        self._lock = threading.Lock()

    def link(self, host, port):
        key = (str(host).strip().lower(), int(port))
        with self._lock:
            if key not in self._links:
                self._links[key] = self._factory(host, port)
            return self._links[key]

    def close(self):
        with self._lock:
            links = list(self._links.values())
        for link in links:
            link.close()


class SunSpecMeter(ModbusTcpMeter):
    """A SunSpec meter; its meter model is looked up again on each new connection."""

    def __init__(self, host, port=502, unit_id=1, **kwargs):
        super().__init__(host, port, unit_id, **kwargs)
        self.model = None

    def read_power(self):
        """The meter's power; a shared link that stays busy keeps the meter model it found."""

        model = self.model
        try:
            return super().read_power()
        except SunSpecLinkBusy:
            self.model = model
            raise

    def _read(self, client):
        if self.model is None:
            self.model = locate_meter(client)
        return read_meter_power(client, self.model)

    def close(self):
        self.model = None
        super().close()

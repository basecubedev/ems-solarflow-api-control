# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the sun offered that nobody took, and what the house bought, half-hour by half-hour.

A measured half-hour holds:

- ``unused_full_wh``: PV the panels could have given while a full battery
  was not allowed to export, so the device held it back;
- ``unused_limit_wh``: PV held back while a battery charged at its limit;
- ``export_wh`` and ``import_wh``: what the grid meter counted out and in,
  from its five-minute means split by sign, so a half-hour that both
  exported and imported keeps both;
- ``output_wh``, ``charge_wh`` and ``ac_charge_wh``: what the devices gave
  the house, sent into their batteries and took from the grid to charge.

The PV a device could have given is the PV model's power for the half-hour's
irradiance; only the part above ``1 + NOISE_SHARE`` times what it gave
counts, and only in the half-hours the model itself leaves out of its
learning as held back (``pv_model.learnable``, with the charge ceilings the
model learned over its whole history). An estimate, never a
measurement: the devices report what they gave, not what they held back.

A modelled half-hour stands for a day with no readings at all: the PV
model's power for the satellite irradiance and the load model's power run
through today's batteries (``battery.project``); its ``surplus_wh`` is
export and held-back PV together, which a model cannot tell apart.

Import-side-effect-free.
"""

from collections import defaultdict
from dataclasses import dataclass, replace

from ems.forecast import pv_model, sun
from ems.forecast import battery as battery_module

SLOT_SECONDS = 1800
NOISE_SHARE = 0.1
HELD_BACK = {"battery_full": "unused_full_wh", "charge_limit": "unused_limit_wh"}
ENERGY_FIELDS = ("unused_full_wh", "unused_limit_wh", "export_wh", "import_wh", "output_wh", "charge_wh", "ac_charge_wh", "surplus_wh")


@dataclass
class HalfHour:
    start: int
    unused_full_wh: float = 0.0
    unused_limit_wh: float = 0.0
    export_wh: float = 0.0
    import_wh: float = 0.0
    output_wh: float = 0.0
    charge_wh: float = 0.0
    ac_charge_wh: float = 0.0
    surplus_wh: float = 0.0
    modelled: bool = False

    def energies(self):
        return {name: getattr(self, name) for name in ENERGY_FIELDS}


def _slot(epoch):
    return epoch - epoch % SLOT_SECONDS


def grid_by_half_hour(samples):
    """``{half-hour start: (import_wh, export_wh, seconds)}`` from ``(start, watts, seconds)`` meter means."""

    result = defaultdict(lambda: [0.0, 0.0, 0])
    for start, watts, seconds in samples:
        if watts is None or seconds <= 0:
            continue
        entry = result[_slot(start)]
        energy = watts * seconds / 3600.0
        if energy >= 0:
            entry[0] += energy
        else:
            entry[1] -= energy
        entry[2] += seconds
    return {start: tuple(values) for start, values in result.items()}


def _measured_pv(slot):
    total = slot.solar.get(pv_model.TOTAL)
    if total is not None:
        return total
    return sum(value for name, value in slot.solar.items() if value is not None)


def held_back_w(slot, model, irradiance, ceilings, temperatures=None):
    """``(field, watts)`` a device held back in a half-hour, or ``None`` when it held nothing back or the model cannot say; ``temperatures`` the half-hours' air temperature where known."""

    reason = pv_model.learnable(slot, ceilings.get(slot.device))
    target = HELD_BACK.get(reason)
    if target is None or model is None:
        return None
    potential, _source = model.power(slot.device, pv_model.TOTAL, slot.start, SLOT_SECONDS, irradiance.get(slot.start), (temperatures or {}).get(slot.start))
    if potential is None:
        return None
    measured = max(0.0, _measured_pv(slot))
    missing = potential - measured * (1.0 + NOISE_SHARE)
    return (target, missing) if missing > 0 else None


def measured(slots, irradiance, model, grid, min_grid_share=0.8, temperatures=None):
    """``{start: HalfHour}`` for every half-hour the grid meter covered at least ``min_grid_share`` of; ``temperatures`` the half-hours' air temperature where known."""

    result = {}
    for start, (imported, exported, seconds) in grid.items():
        if seconds < min_grid_share * SLOT_SECONDS:
            continue
        result[start] = HalfHour(start=start, import_wh=imported, export_wh=exported)
    ceilings = getattr(model, "charge_ceilings", None) or {}
    hours = SLOT_SECONDS / 3600.0
    for slot in slots:
        half_hour = result.get(slot.start)
        if half_hour is None:
            continue
        half_hour.output_wh += max(0.0, slot.output or 0.0) * hours
        half_hour.charge_wh += max(0.0, slot.pack_out or 0.0) * hours
        half_hour.ac_charge_wh += max(0.0, slot.grid_input or 0.0) * hours
        held = held_back_w(slot, model, irradiance, ceilings, temperatures)
        if held is not None:
            name, watts = held
            setattr(half_hour, name, getattr(half_hour, name) + watts * hours)
    return result


def modelled(starts, model, irradiance, load_w, batteries, devices, temperatures=None):
    """``{start: HalfHour}`` for half-hours without readings, from the models; ``load_w(start)`` is the load model's power, ``temperatures`` the half-hours' air temperature where known.

    A night half-hour needs no irradiance; a daylight one without it, or any
    without a load, is left out.
    """

    usable = []
    for start in sorted(starts):
        ghi = irradiance.get(start)
        if ghi is None and model is not None and sun.solar_position(start + SLOT_SECONDS / 2, model.latitude, model.longitude).elevation <= 0:
            ghi = 0.0
        load = load_w(start)
        if ghi is None or load is None:
            continue
        usable.append((start, ghi, load))
    if not usable:
        return {}
    pv_w = defaultdict(list)
    for start, ghi, _load in usable:
        for device in devices:
            watts, _source = model.power(device, pv_model.TOTAL, start, SLOT_SECONDS, ghi, (temperatures or {}).get(start)) if model is not None else (None, None)
            pv_w[device].append(watts or 0.0)
    starts_used = [start for start, _ghi, _load in usable]
    runs = battery_module.project(
        [replace(item, soc=item.min_soc) for item in batteries],
        dict(pv_w),
        [load for _start, _ghi, load in usable],
        starts_used,
        SLOT_SECONDS,
    )
    result = {}
    for index, start in enumerate(starts_used):
        charge = sum(run.charge_wh[index] for run in runs.devices.values())
        result[start] = HalfHour(
            start=start,
            import_wh=runs.import_wh[index],
            surplus_wh=runs.surplus_wh[index],
            output_wh=max(0.0, runs.load_wh[index] - runs.import_wh[index]),
            charge_wh=charge,
            modelled=True,
        )
    return result


def kwh_name(name):
    """An energy field's name for its kWh sum: ``export_wh`` becomes ``export_kwh``."""

    return name[: -len("_wh")] + "_kwh"


def month_totals(half_hours, month_of):
    """``{month: {"<field>_kwh": kWh, "import_modelled_kwh": the modelled part of the import, "half_hours": n, "modelled": n}}``."""

    result = {}
    for half_hour in half_hours:
        month = month_of(half_hour.start)
        entry = result.setdefault(month, {**{kwh_name(name): 0.0 for name in ENERGY_FIELDS}, "import_modelled_kwh": 0.0, "half_hours": 0, "modelled": 0})
        for name, value in half_hour.energies().items():
            entry[kwh_name(name)] += value / 1000.0
        entry["half_hours"] += 1
        if half_hour.modelled:
            entry["modelled"] += 1
            entry["import_modelled_kwh"] += half_hour.import_wh / 1000.0
    return result

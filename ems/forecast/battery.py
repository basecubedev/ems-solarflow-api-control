# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""How the batteries' charge will go: the forecast PV and load run through the EMS's rules, step by step.

A deliberately simple picture of what the EMS does, enough to say when a
battery is full and when it reaches its minimum:

- the house is served from PV first; the share of the load a device covers
  follows its share of the PV, so each device stores the same fraction of
  its own PV;
- a surplus charges each battery up to its charge limit and its maximum
  charge (``max_soc``); what no battery takes is exported where the device
  may export and curtailed where it may not (one figure, ``surplus``);
- a deficit is drawn from the batteries in proportion to the energy each
  holds above its minimum (``min_soc``, the winter minimum included), up to
  their discharge limit; the rest comes from the grid.

The minimum and maximum are the device's current ones, read from the
history, so a winter minimum counts as it stands. Nothing here decides a
write.

Import-side-effect-free.
"""

from dataclasses import dataclass, field

DEFAULT_EFFICIENCY = 0.92
FULL_MARGIN_PERCENT = 0.5
MIN_MARGIN_PERCENT = 0.5


@dataclass(frozen=True)
class Battery:
    """One device's battery as the projection needs it; powers in W, energy in kWh, charge in percent."""

    name: str
    soc: float
    capacity_kwh: float
    min_soc: float = 10.0
    max_soc: float = 100.0
    charge_limit_w: float = 1000.0
    discharge_limit_w: float = 800.0
    efficiency: float = DEFAULT_EFFICIENCY


@dataclass
class DeviceRun:
    soc: list = field(default_factory=list)
    full: list = field(default_factory=list)
    charge_wh: list = field(default_factory=list)
    discharge_wh: list = field(default_factory=list)
    full_at: int | None = None
    min_at: int | None = None


@dataclass
class Run:
    """One projection: per step the grid import, the surplus no battery took, and each device's course."""

    starts: list
    step_seconds: int
    import_wh: list = field(default_factory=list)
    surplus_wh: list = field(default_factory=list)
    load_wh: list = field(default_factory=list)
    pv_wh: list = field(default_factory=list)
    devices: dict = field(default_factory=dict)
    total_soc: list = field(default_factory=list)
    all_full: list = field(default_factory=list)
    all_min: list = field(default_factory=list)
    total_full_at: int | None = None


def _energy_kwh(battery, soc):
    return battery.capacity_kwh * soc / 100.0


def project(batteries, pv_w, load_w, starts, step_seconds):
    """Run the batteries through ``pv_w`` (per device name, a list per step) and ``load_w`` (a list per step)."""

    hours = step_seconds / 3600.0
    run = Run(starts=list(starts), step_seconds=step_seconds)
    state = {battery.name: battery.soc for battery in batteries}
    for battery in batteries:
        run.devices[battery.name] = DeviceRun()
    total_capacity = sum(battery.capacity_kwh for battery in batteries)
    for index, start in enumerate(starts):
        pv = {battery.name: max(0.0, (pv_w.get(battery.name) or [0.0] * len(starts))[index] or 0.0) for battery in batteries}
        extra_pv = sum(max(0.0, (values[index] or 0.0)) for name, values in pv_w.items() if name not in state)
        load = max(0.0, load_w[index] or 0.0)
        pv_total = sum(pv.values()) + extra_pv
        net_w = pv_total - load
        charged = {battery.name: 0.0 for battery in batteries}
        discharged = {battery.name: 0.0 for battery in batteries}
        imported = 0.0
        surplus = 0.0
        if net_w >= 0:
            fraction = net_w / pv_total if pv_total > 0 else 0.0
            leftover = extra_pv * fraction * hours
            for battery in batteries:
                offered = pv[battery.name] * fraction * hours
                room = max(0.0, _energy_kwh(battery, battery.max_soc) - _energy_kwh(battery, state[battery.name])) * 1000.0
                takes = min(offered, battery.charge_limit_w * hours, room / battery.efficiency if battery.efficiency > 0 else room)
                charged[battery.name] = takes
                leftover += offered - takes
            for battery in sorted(batteries, key=lambda item: state[item.name]):
                if leftover <= 0:
                    break
                room = max(0.0, _energy_kwh(battery, battery.max_soc) - _energy_kwh(battery, state[battery.name])) * 1000.0
                spare_rate = battery.charge_limit_w * hours - charged[battery.name]
                takes = max(0.0, min(leftover, spare_rate, room / battery.efficiency - charged[battery.name]))
                charged[battery.name] += takes
                leftover -= takes
            surplus = max(0.0, leftover)
        else:
            deficit = -net_w * hours
            holdings = {
                battery.name: max(0.0, _energy_kwh(battery, state[battery.name]) - _energy_kwh(battery, battery.min_soc)) * 1000.0
                for battery in batteries
            }
            held = sum(holdings.values())
            for battery in batteries:
                if held <= 0:
                    break
                share = deficit * holdings[battery.name] / held
                gives = min(share, battery.discharge_limit_w * hours, holdings[battery.name] * battery.efficiency)
                discharged[battery.name] = gives
            for battery in sorted(batteries, key=lambda item: -holdings[item.name]):
                missing = deficit - sum(discharged.values())
                if missing <= 1e-9:
                    break
                spare = min(battery.discharge_limit_w * hours, holdings[battery.name] * battery.efficiency) - discharged[battery.name]
                discharged[battery.name] += max(0.0, min(missing, spare))
            imported = max(0.0, deficit - sum(discharged.values()))
        for battery in batteries:
            stored = charged[battery.name] * battery.efficiency - (discharged[battery.name] / battery.efficiency if battery.efficiency > 0 else 0.0)
            soc = state[battery.name] + stored / 1000.0 / battery.capacity_kwh * 100.0 if battery.capacity_kwh > 0 else state[battery.name]
            soc = max(0.0, min(100.0, soc))
            state[battery.name] = soc
            device = run.devices[battery.name]
            device.soc.append(soc)
            device.charge_wh.append(charged[battery.name])
            device.discharge_wh.append(discharged[battery.name])
            end = start + step_seconds
            is_full = soc >= battery.max_soc - FULL_MARGIN_PERCENT
            device.full.append(is_full)
            if device.full_at is None and is_full:
                device.full_at = end
            if device.min_at is None and discharged[battery.name] > 0 and soc <= battery.min_soc + MIN_MARGIN_PERCENT:
                device.min_at = end
        run.import_wh.append(imported)
        run.surplus_wh.append(surplus)
        run.load_wh.append(load * hours)
        run.pv_wh.append(pv_total * hours)
        if total_capacity > 0:
            total = sum(_energy_kwh(battery, state[battery.name]) for battery in batteries) / total_capacity * 100.0
            run.total_soc.append(total)
            all_full = all(state[battery.name] >= battery.max_soc - FULL_MARGIN_PERCENT for battery in batteries)
            run.all_full.append(all_full)
            run.all_min.append(all(state[battery.name] <= battery.min_soc + MIN_MARGIN_PERCENT for battery in batteries))
            if run.total_full_at is None and all_full:
                run.total_full_at = start + step_seconds
        else:
            run.total_soc.append(None)
            run.all_full.append(False)
            run.all_min.append(False)
    return run

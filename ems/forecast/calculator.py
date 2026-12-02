# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What one more battery would have done over the past year, replayed half-hour by half-hour.

Not a yearly sum divided: the extra battery starts empty and lives through
every half-hour in order, so a summer that fills it every noon and a winter
that never does come out as they were, and so does a night whose house
needs little more than the existing battery already gives.

Two kinds of extra battery:

- ``pack``: one more battery on a device already there (DC). It is offered
  its device's share of what the devices held back with their batteries
  full and of what went to the grid, charges within what the device's
  charge limit leaves beside its share of the batteries' charge, and gives
  to the house within what its discharge limit leaves beside its share of
  what the devices already give. It adds no standby.
- ``device``: a second device charging from the grid side (AC), within its
  own limits, from the same energy; the EMS lends it the held-back PV as it
  does a surplus export. It adds its standby around the clock.

PV held back while a battery charged at its limit is never offered: that
is a limit of power, which a larger battery does not lift.

The house's import a battery could cover leaves out what the devices took
from the grid to charge their own batteries. The efficiency is the round
trip's proportional part (half on the way in, half on the way out); the
running loss is drawn while the extra battery gives to the house and, for
a pack, the devices would otherwise rest; the standby counts every
half-hour. Energy is Wh unless a name says kWh.

Import-side-effect-free.
"""

import math
from dataclasses import dataclass, field

SLOT_SECONDS = 1800
HOURS = SLOT_SECONDS / 3600.0
FULL_SHARE = 0.95
KNEE_SHARE = 0.5
YEAR_DAYS = 365
SCENARIOS = ("pack", "device")
DEFAULTS = {
    "pack": {"capacity_kwh": 1.92, "efficiency": 0.92, "running_loss_w": 18.0, "standby_w": 0.0, "charge_w": None, "discharge_w": None},
    "device": {"capacity_kwh": 1.92, "efficiency": 0.90, "running_loss_w": 18.0, "standby_w": 4.0, "charge_w": 800.0, "discharge_w": 800.0},
}
BOUNDS = {
    "capacity_kwh": (0.1, 50.0),
    "efficiency": (0.5, 1.0),
    "running_loss_w": (0.0, 200.0),
    "standby_w": (0.0, 100.0),
    "charge_w": (50.0, 10000.0),
    "discharge_w": (50.0, 10000.0),
    "price_per_kwh": (0.0, 10.0),
    "feed_in_per_kwh": (0.0, 10.0),
    "battery_price": (0.0, 100000.0),
    "lifetime_years": (1.0, 40.0),
}
CURVE_STEP_KWH = 0.5
CURVE_POINTS = 12


@dataclass(frozen=True)
class Scenario:
    kind: str
    capacity_kwh: float
    efficiency: float
    running_loss_w: float
    standby_w: float
    charge_w: float
    discharge_w: float
    share: float = 1.0


@dataclass(frozen=True)
class Prices:
    price_per_kwh: float = 0.0
    feed_in_per_kwh: float = 0.0
    battery_price: float = 0.0
    lifetime_years: float = 15.0


@dataclass
class Replay:
    """Totals of one replay, in Wh, and per month and per day what the extra battery did."""

    delivered_wh: float = 0.0
    charged_wh: float = 0.0
    from_export_wh: float = 0.0
    standby_wh: float = 0.0
    running_wh: float = 0.0
    half_hours: int = 0
    months: dict = field(default_factory=dict)
    full_days: set = field(default_factory=set)
    days: set = field(default_factory=set)


def clamp(name, value):
    low, high = BOUNDS[name]
    return min(high, max(low, value))


def scenario_from(kind, values, device_limits, share=1.0):
    """A ``Scenario`` from request values, the kind's defaults and, for a pack, the device's limits ``(charge_w, discharge_w)``.

    ``share`` is the part of the devices' charge and output the pack's device
    carries, one over the number of devices with a battery.
    """

    kind = kind if kind in SCENARIOS else "pack"
    merged = dict(DEFAULTS[kind])
    for name, value in (values or {}).items():
        if name in merged and value is not None and math.isfinite(value):
            merged[name] = clamp(name, value)
    if kind == "pack":
        merged["charge_w"] = merged["charge_w"] or device_limits[0]
        merged["discharge_w"] = merged["discharge_w"] or device_limits[1]
    return Scenario(kind=kind, share=min(1.0, max(0.0, share)), **merged)


@dataclass(frozen=True)
class Step:
    """One half-hour as the replay reads it, its day and month named once."""

    day: str
    month: str
    offered_wh: float
    unused_full_wh: float
    charge_wh: float
    import_wh: float
    output_wh: float


def prepare(half_hours, day_of, month_of):
    """``Step``s in time order from ``unused.HalfHour``s; ``day_of`` and ``month_of`` name an epoch's local day and month."""

    steps = []
    for half_hour in sorted(half_hours, key=lambda item: item.start):
        steps.append(
            Step(
                day=day_of(half_hour.start),
                month=month_of(half_hour.start),
                offered_wh=half_hour.unused_full_wh + half_hour.export_wh + half_hour.surplus_wh,
                unused_full_wh=half_hour.unused_full_wh,
                charge_wh=half_hour.charge_wh,
                import_wh=max(0.0, half_hour.import_wh - half_hour.ac_charge_wh),
                output_wh=half_hour.output_wh,
            )
        )
    return steps


def replay(steps, scenario):
    """Run the extra battery through prepared ``steps``."""

    capacity = scenario.capacity_kwh * 1000.0
    way = math.sqrt(scenario.efficiency)
    pack = scenario.kind == "pack"
    stored = 0.0
    result = Replay()
    for step in steps:
        month = result.months.get(step.month)
        if month is None:
            month = result.months[step.month] = {"delivered_wh": 0.0, "charged_wh": 0.0, "days": set(), "full_days": set()}
        result.half_hours += 1
        result.days.add(step.day)
        month["days"].add(step.day)
        charge_room = scenario.charge_w * HOURS
        offered = step.offered_wh
        free = step.unused_full_wh
        if pack:
            charge_room = max(0.0, charge_room - step.charge_wh * scenario.share)
            offered *= scenario.share
            free *= scenario.share
        takes = max(0.0, min(offered, charge_room, (capacity - stored) / way))
        if takes > 0:
            stored += takes * way
            result.charged_wh += takes
            month["charged_wh"] += takes
            result.from_export_wh += max(0.0, takes - free)
        if stored >= FULL_SHARE * capacity:
            result.full_days.add(step.day)
            month["full_days"].add(step.day)
        if step.import_wh > 0 and stored > 0:
            give_room = scenario.discharge_w * HOURS
            if pack:
                give_room = max(0.0, give_room - step.output_wh * scenario.share)
            wanted = min(step.import_wh, give_room)
            running = scenario.running_loss_w * HOURS if not pack or step.output_wh <= 0.0 else 0.0
            if wanted > 0 and stored > running:
                gives = min(wanted, (stored - running) * way)
                stored -= gives / way + running
                result.delivered_wh += gives
                result.running_wh += running
                month["delivered_wh"] += gives
        result.standby_wh += scenario.standby_w * HOURS
    return result


def yearly(result, prices, capacity_kwh):
    """The replay as a year: energy, money, cycles and the cost of each stored kWh, scaled when it covers less than a year."""

    covered_days = result.half_hours * HOURS / 24.0
    scale = YEAR_DAYS / covered_days if covered_days > 0 else 0.0
    delivered = result.delivered_wh / 1000.0 * scale
    standby = result.standby_wh / 1000.0 * scale
    net = delivered - standby
    from_export = result.from_export_wh / 1000.0 * scale
    savings = net * prices.price_per_kwh - from_export * prices.feed_in_per_kwh
    lifetime_kwh = delivered * prices.lifetime_years
    return {
        "covered_days": round(covered_days, 1),
        "scaled": covered_days < YEAR_DAYS - 0.5,
        "delivered_kwh": round(delivered, 1),
        "standby_kwh": round(standby, 1),
        "net_kwh": round(net, 1),
        "from_export_kwh": round(from_export, 1),
        "savings": round(savings, 2),
        "full_cycles": round(delivered / capacity_kwh, 1) if capacity_kwh > 0 else None,
        "full_days": round(len(result.full_days) * scale) if result.days else 0,
        "cost_per_kwh": round(prices.battery_price / lifetime_kwh, 3) if lifetime_kwh > 0 and prices.battery_price > 0 else None,
        "payback_years": round(prices.battery_price / savings, 1) if savings > 0 and prices.battery_price > 0 else None,
    }


def months(result):
    """Per month: what the extra battery gave the house and on what share of the days it got full."""

    rows = []
    for month in sorted(result.months):
        entry = result.months[month]
        days = len(entry["days"])
        rows.append(
            {
                "month": month,
                "delivered_kwh": round(entry["delivered_wh"] / 1000.0, 2),
                "charged_kwh": round(entry["charged_wh"] / 1000.0, 2),
                "full_share": round(len(entry["full_days"]) / days, 3) if days else 0.0,
                "days": days,
            }
        )
    return rows


def curve(steps, scenario, prices, step_kwh=CURVE_STEP_KWH, points=CURVE_POINTS):
    """``[{capacity_kwh, net_kwh, delivered_kwh}]`` for growing capacities, and their knee."""

    rows = []
    for index in range(1, points + 1):
        capacity = round(step_kwh * index, 3)
        sized = Scenario(**{**scenario.__dict__, "capacity_kwh": capacity})
        year = yearly(replay(steps, sized), prices, capacity)
        rows.append({"capacity_kwh": capacity, "net_kwh": year["net_kwh"], "delivered_kwh": year["delivered_kwh"]})
    return rows, knee(rows)


def knee(rows):
    """The largest size up to which every added step still delivered at least ``KNEE_SHARE`` of what the first did, or ``None``.

    The gains are the energy delivered, measured from no extra battery at all,
    so a standby that is the same at every size does not move the knee.
    """

    if len(rows) < 2:
        return None
    first_gain = rows[0]["delivered_kwh"]
    if first_gain <= 0:
        return None
    for previous, current in zip(rows, rows[1:]):
        if current["delivered_kwh"] - previous["delivered_kwh"] < KNEE_SHARE * first_gain:
            return previous["capacity_kwh"]
    return rows[-1]["capacity_kwh"]


def calculate(steps, scenario, prices, with_curve=True):
    """The whole answer for one scenario: the year, its months and, unless left out, the capacity curve."""

    result = replay(steps, scenario)
    rows, knee_kwh = curve(steps, scenario, prices) if with_curve else (None, None)
    return {
        "scenario": scenario.__dict__,
        "prices": prices.__dict__,
        "year": yearly(result, prices, scenario.capacity_kwh),
        "months": months(result),
        "curve": rows,
        "knee_kwh": knee_kwh,
    }

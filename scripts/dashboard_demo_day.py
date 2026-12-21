# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A changeable autumn day for the documentation website's dashboard demo.

Two devices as the preview names them: WR1, a SolarFlow with 1.6 kWp of PV and
one 0.96 kWh battery, and WR2, a 2.88 kWh AC battery without PV. The sun follows its real
course over the preview's place (51.3 N, 9.5 E) on 20 and 21 October 2026,
clouds pass in front of it in a sequence drawn from a fixed seed, and the house
draws what a household draws: a fridge that cycles, an office, a washing
machine, a dishwasher, a kettle, cooking and the evening's lights.

The EMS is modelled as it steers, simplified: it aims the grid at 0 W one
reading behind the load, PV first, then the batteries weighted by their usable
energy (capacity times the points above the reserve, docs/technical/
control-logic.md "Battery Balancing"), gently within a few points of the
reserve, at most 800 W in all; PV the house does not need charges WR1's own battery, and
once that is full its PV passes on, up to what WR1 may deliver beside the
house, and WR2 charges from it behind a start and a stop threshold; what is
left is curtailed; batteries within a point of their reserve rest at night
(control-logic.md "Battery Care"). Pure and
deterministic, so the demo shows the same day on every build.
"""

import math
import random
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Europe/Berlin")
LATITUDE, LONGITUDE = 51.3, 9.5
STEP = 20
KWP = 1.6
MAX_TOTAL_W = 800
DEVICE_MAX_W = 800
CHARGE_MAX_W = 800
MIN_SOC, MAX_SOC = 15.0, 100.0
CAPACITY_WH = {"WR1": 960.0, "WR2": 2880.0}
EFFICIENCY = 0.92
START_SOC = {"WR1": 34.0, "WR2": 30.0}
CHARGE_START_W, CHARGE_STOP_W = 80.0, 30.0
CHARGE_START_S, CHARGE_STOP_S = 40, 40
SIMULATION_START = datetime(2026, 10, 20, 0, 0, tzinfo=ZONE)


def local(hour, minute=0, day=21):
    return datetime(2026, 10, day, hour, minute, tzinfo=ZONE)


def _clear_sky_w(moment):
    """What 1.6 kWp facing south at a 35 degree tilt deliver under a clear sky.

    The sun's elevation and azimuth from its declination, the equation of time
    and the hour angle; the beam on the tilted plane by the angle of incidence,
    with the air mass's attenuation (Meinel), and a diffuse share the plane sees
    of the sky; a performance ratio of 0.86.
    """

    utc = moment.astimezone(timezone.utc)
    day = utc.timetuple().tm_yday
    declination = math.radians(23.44) * math.sin(math.radians(360 / 365 * (284 + day)))
    b = math.radians(360 / 365 * (day - 81))
    equation_of_time = 9.87 * math.sin(2 * b) - 7.53 * math.cos(b) - 1.5 * math.sin(b)
    solar_hour = utc.hour + utc.minute / 60 + utc.second / 3600 + LONGITUDE / 15 + equation_of_time / 60
    angle = math.radians(15 * (solar_hour - 12))
    latitude = math.radians(LATITUDE)
    sin_elevation = math.sin(latitude) * math.sin(declination) + math.cos(latitude) * math.cos(declination) * math.cos(angle)
    if sin_elevation <= 0.01:
        return 0.0
    elevation = math.asin(sin_elevation)
    azimuth = math.atan2(math.sin(angle), math.cos(angle) * math.sin(latitude) - math.tan(declination) * math.cos(latitude))
    tilt = math.radians(35)
    incidence = math.sin(elevation) * math.cos(tilt) + math.cos(elevation) * math.sin(tilt) * math.cos(azimuth)
    beam = 1353 * 0.7 ** ((1 / sin_elevation) ** 0.678)
    plane = beam * max(0.0, incidence) + 0.1 * beam * (1 + math.cos(tilt)) / 2
    return KWP * plane * 0.86


def _sky(start, end, seed, sunny_s, cloudy_s, overcast_until):
    """(start, end, factor) spans: sunny breaks and passing clouds, ramped at their edges."""

    rng = random.Random(seed)
    spans, moment, sunny = [], start, True
    while moment < end:
        hours = moment.hour + moment.minute / 60
        overcast = 9.0 <= hours < overcast_until
        if sunny and not overcast:
            length, factor = rng.uniform(*sunny_s), rng.uniform(0.85, 1.0)
        else:
            length, factor = rng.uniform(*cloudy_s), rng.uniform(0.18, 0.42)
        spans.append((moment, moment + timedelta(seconds=length), factor))
        moment += timedelta(seconds=length)
        sunny = not sunny
    return spans


def _cloud_factor(spans, moment):
    for index, (start, end, factor) in enumerate(spans):
        if start <= moment < end:
            edge = min((moment - start).total_seconds(), (end - moment).total_seconds())
            if edge >= 45 or index == 0:
                return factor
            neighbour = spans[index - 1][2] if (moment - start).total_seconds() < 45 else (spans[index + 1][2] if index + 1 < len(spans) else factor)
            share = 0.5 + edge / 90
            return factor * share + neighbour * (1 - share)
    return 0.5


def _between(moment, start, minutes):
    return start <= moment < start + timedelta(minutes=minutes)


def _consumers(moment):
    """The metered consumers, in the preview's ids, and what else the house draws."""

    day = moment.day
    minutes = moment.hour * 60 + moment.minute + moment.second / 60
    fridge = 92.0 if (minutes % 45) < 18 else 1.5
    office = 0.0
    if 8 * 60 + 40 <= minutes < 17 * 60 + 10 and moment.weekday() < 5:
        office = 85.0 + 25.0 * math.sin(minutes / 7.0)
    washer, dishwasher = 0.0, 0.0
    wash = local(10, 20, day)
    if _between(moment, wash, 14):
        washer = 2050.0
    elif _between(moment, wash + timedelta(minutes=14), 46):
        washer = 180.0 + 60.0 * math.sin(minutes * 3.1)
    elif _between(moment, wash + timedelta(minutes=60), 9):
        washer = 480.0
    dish = local(14, 10, day)
    if _between(moment, dish, 11) or _between(moment, dish + timedelta(minutes=46), 7):
        dishwasher = 1900.0
    elif _between(moment, dish + timedelta(minutes=11), 35):
        dishwasher = 120.0
    elif _between(moment, dish + timedelta(minutes=53), 20):
        dishwasher = 40.0
    other = 175.0
    if _between(moment, local(7, 5, day), 3) or _between(moment, local(16, 2, day), 3):
        other += 2000.0
    if _between(moment, local(7, 20, day), 2):
        other += 1250.0
    if _between(moment, local(11, 48, day), 24):
        other += 1400.0 if int(minutes * 2) % 3 else 600.0
    if _between(moment, local(18, 20, day), 38):
        other += 1900.0 if int(minutes * 1.5) % 4 else 700.0
    if 17 * 60 + 30 <= minutes < 23 * 60 + 15:
        other += 160.0 + 70.0 * math.sin(minutes / 11.0)
    readings = {"fridge": fridge, "office": max(0.0, office), "washer": washer, "dishwasher": dishwasher}
    return {key: round(value, 1) for key, value in readings.items()}, round(other, 1)


def _share(need, weights, caps):
    """Split the power the house needs between the batteries by usable energy, each within its cap."""

    shares = {name: 0.0 for name in weights}
    open_names = [name for name in weights if weights[name] > 0 and caps[name] > 0]
    while need > 0.5 and open_names:
        total = sum(weights[name] for name in open_names)
        given = {name: min(need * weights[name] / total, caps[name] - shares[name]) for name in open_names}
        for name, power in given.items():
            shares[name] += power
        need -= sum(given.values())
        open_names = [name for name in open_names if shares[name] < caps[name] - 0.01]
    return shares


def _care(soc, pv):
    """Battery care as docs/technical/control-logic.md "Battery Care" has it with
    the defaults outside winter: the most the battery may add to its PV."""

    points = soc - MIN_SOC
    margin = min(pv, max(0.2 * pv, 35.0))
    if points <= 1:
        return margin
    if points >= 3:
        return float(DEVICE_MAX_W)
    return max(margin, 50.0 + (DEVICE_MAX_W - 50.0) * max(0.0, points - 2) ** 2)


def simulate(end):
    """One state every STEP seconds from SIMULATION_START up to ``end``."""

    sky = {
        20: _sky(local(0, 0, 20), local(0, 0, 21), 2010, (420, 1500), (90, 360), 9.0),
        21: _sky(local(0, 0, 21), local(0, 0, 22), 2103, (300, 1200), (120, 540), 9.5),
    }
    soc = dict(START_SOC)
    charging, above, below = False, 0, 0
    measured = 300.0
    moment = SIMULATION_START
    noise = random.Random(7)
    states = []
    while moment <= end:
        pv = round(_clear_sky_w(moment) * _cloud_factor(sky[moment.day], moment), 1)
        consumers, other = _consumers(moment)
        load = sum(consumers.values()) + other
        target = min(measured, MAX_TOTAL_W)
        resting = pv < 20 and all(soc[name] - MIN_SOC <= 1 for name in soc)
        pv_used = 0.0 if resting else min(pv, target)
        need = 0.0 if resting else target - pv_used
        weights = {name: CAPACITY_WH[name] / 1000 * max(0.0, soc[name] - MIN_SOC) / 100 for name in soc}
        caps = {
            "WR1": min(DEVICE_MAX_W - pv_used, _care(soc["WR1"], pv)),
            "WR2": 0.0 if charging else _care(soc["WR2"], 0.0),
        }
        discharge = _share(need, weights, caps)
        surplus = max(0.0, pv - pv_used)
        room = (MAX_SOC - soc["WR1"]) / 100 * CAPACITY_WH["WR1"] * 3600 / STEP / EFFICIENCY
        charge_own = min(surplus, CHARGE_MAX_W, max(0.0, room))
        passed = min(surplus - charge_own, max(0.0, DEVICE_MAX_W - pv_used - discharge["WR1"]))
        above = above + STEP if passed > CHARGE_START_W else 0
        below = below + STEP if passed < CHARGE_STOP_W else 0
        if not charging and above >= CHARGE_START_S and soc["WR2"] < MAX_SOC:
            charging = True
        if charging and (below >= CHARGE_STOP_S or soc["WR2"] >= MAX_SOC):
            charging = False
        ac_charge = min(passed, CHARGE_MAX_W) if charging else 0.0
        outputs = {"WR1": pv_used + discharge["WR1"] + passed, "WR2": discharge["WR2"]}
        targets = {"WR1": pv_used + discharge["WR1"], "WR2": -ac_charge if ac_charge > 0 else discharge["WR2"]}
        battery = {"WR1": charge_own - discharge["WR1"], "WR2": ac_charge - discharge["WR2"]}
        for name, power in battery.items():
            gain = power * EFFICIENCY if power > 0 else power / EFFICIENCY
            soc[name] = min(MAX_SOC, max(MIN_SOC, soc[name] + gain * STEP / 3600 / CAPACITY_WH[name] * 100))
        grid = load - sum(outputs.values()) + ac_charge + noise.uniform(-6, 6)
        states.append({
            "time": moment,
            "pv": pv,
            "load": round(load, 1),
            "consumers": consumers,
            "other": other,
            "grid": round(grid, 1),
            "measured": round(measured, 1),
            "requested": round(target, 1),
            "resting": resting,
            "devices": {
                name: {
                    "pv": pv if name == "WR1" else 0.0,
                    "output": round(outputs[name], 1),
                    "ac_charge": round(ac_charge, 1) if name == "WR2" else 0.0,
                    "battery": round(battery[name], 1),
                    "soc": round(soc[name], 1),
                    "target": round(targets[name], 1),
                }
                for name in ("WR1", "WR2")
            },
        })
        measured = load
        moment += timedelta(seconds=STEP)
    return states


def device_fields(base, state):
    """A preview device updated to one state of the day."""

    device = dict(base)
    pv, output, ac_charge, battery, soc, target = (state[key] for key in ("pv", "output", "ac_charge", "battery", "soc", "target"))
    charging = ac_charge > 0
    device.update({
        "pv_input_w": round(pv),
        "pv_inputs_w": [round(pv / 2), round(pv - round(pv / 2)), 0, 0] if base.get("hardware", {}).get("pv") else base.get("pv_inputs_w"),
        "output_w": round(output),
        "ac_charge_w": round(ac_charge),
        "battery_power_w": round(battery),
        "soc": round(soc),
        "ac_mode": 1 if charging else 2,
        "pack_input_w": round(max(0.0, -battery)),
        "pack_output_w": round(max(0.0, battery)),
        "target_w": round(target),
        "allocated_target_w": round(target),
        "output_limit_w": 0 if charging else round(target),
        "input_limit_w": round(ac_charge),
        "remain_minutes": round((soc - MIN_SOC) / 100 * CAPACITY_WH[base["name"]] / -battery * 60) if battery < -5 else None,
    })
    return device


def totals(states):
    """The energy of a run of states, in Wh, as the dashboard's period cards count it."""

    hours = STEP / 3600
    sums = {"output": 0.0, "import": 0.0, "export": 0.0, "charge": 0.0, "discharge": 0.0, "pv": 0.0, "home": 0.0, "peak": 0.0}
    for state in states:
        output = sum(device["output"] for device in state["devices"].values())
        sums["output"] += output * hours
        sums["import"] += max(0.0, state["grid"]) * hours
        sums["export"] += max(0.0, -state["grid"]) * hours
        sums["charge"] += sum(max(0.0, device["battery"]) for device in state["devices"].values()) * hours
        sums["discharge"] += sum(max(0.0, -device["battery"]) for device in state["devices"].values()) * hours
        sums["pv"] += state["pv"] * hours
        sums["home"] += state["load"] * hours
        sums["peak"] = max(sums["peak"], output)
    return sums


def averaged(states):
    """One state for a run of states, as the history stores an interval: power the mean, SoC the last."""

    count = len(states)
    last = states[-1]

    def mean(read):
        return round(sum(read(state) for state in states) / count, 1)

    return {
        "time": last["time"],
        "pv": mean(lambda state: state["pv"]),
        "load": mean(lambda state: state["load"]),
        "grid": mean(lambda state: state["grid"]),
        "measured": mean(lambda state: state["measured"]),
        "requested": mean(lambda state: state["requested"]),
        "other": mean(lambda state: state["other"]),
        "resting": last["resting"],
        "consumers": {key: mean(lambda state, key=key: state["consumers"][key]) for key in last["consumers"]},
        "devices": {
            name: {
                **{field: mean(lambda state, name=name, field=field: state["devices"][name][field]) for field in ("pv", "output", "ac_charge", "battery", "target")},
                "soc": last["devices"][name]["soc"],
            }
            for name in last["devices"]
        },
    }

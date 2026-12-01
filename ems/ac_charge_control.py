# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Direction decision and charge allocation for AC charging from surplus.

Pure functions over an explicit state value: the controller owns the loop, this
module owns *when* a device changes direction and *how much* each device takes.

Two properties matter more than the arithmetic.

**Entry and exit do not measure the same quantity, and must not.** Before
charging there is no charge to observe, so the signal is the surplus the
discharge side could not absorb — the integrator sits at its floor and the
filtered load is still negative. Once charging, that surplus has been consumed
by the charging itself and the meter reads roughly balanced; measuring it again
would read "no surplus" and leave immediately.

During charging the signal is the *unramped* desired total — the commanded
charge plus the current load, before the ramp limits how far it may move this
cycle. Measuring the ramped value instead makes the exit wait for the ramp: a
house that suddenly draws 1200 W while 900 W is being charged produces a desired
total of zero and a ramped total still deep in charge, so the exit that is meant
to be immediate would take several cycles of drawing from the grid. The ramp
governs how fast the magnitude moves, never which direction is held.

**Entry is deliberate, exit is confirmed but bounded.** Relays move on an AC
mode change and wear is cumulative, so requiring a sustained surplus to
re-enter bounds the switch rate no matter how the load behaves. A charge ends
once ``exit_confirm_cycles`` of the readings since it began showed no surplus
left (1 ends it on the first one): a fridge compressor's inrush is one reading
and no longer ends every charge. While that count runs the direction is held
and the charge winds down as far as the devices stay in charge mode. An import
of at least ``exit_import_w`` ends a charge at once, and so does every reason
the charge is no longer possible: the way back is never blocked by a count.

Entry counts *k of the last n* observations rather than k in a row or a mean
over a window. Each observation is judged against the threshold on its own, so
height can never substitute for duration — a single spike ten times the
threshold is one observation, where a mean would read it as a sustained surplus
and move a relay for something already over. Counting within a window rather
than in a row means one brief dip no longer discards the evidence gathered so
far.
"""

from dataclasses import dataclass, replace

from ems.config import safe_float, safe_int
from ems.models import BATTERY_UNKNOWN
from ems.power_direction import AC_STATUS_CHARGING
from ems.target_control import (
    battery_presence,
    get_device_battery_kwh,
    weighted_limited_allocation,
)

# Why a direction decision came out the way it did. Stable, machine-readable.
REASON_NOT_POSSIBLE = "charging_not_possible"
REASON_HELD = "direction_held"
REASON_CONFIRMING = "entry_confirming"
REASON_ENTERED = "charge_entered"
REASON_LEFT_BELOW_STOP = "surplus_below_stop"
REASON_EXIT_CONFIRMING = "exit_confirming"
REASON_LEFT_LARGE_IMPORT = "import_above_exit_bound"
REASON_ENTRY_RATE_LIMITED = "entry_rate_limited"

SECONDS_PER_HOUR = 3600.0

REFUSAL_PACK_COUNT_UNREPORTED = "pack_count_unreported"
REFUSAL_MAX_SOC_UNREPORTED = "max_soc_unreported"
REFUSAL_MODEL_UNIDENTIFIED = "model_unidentified"


@dataclass(frozen=True)
class ChargeDirectionSettings:
    """The operator-facing thresholds, resolved once per cycle."""

    start_w: int = 150
    stop_w: int = 35
    entry_confirm_cycles: int = 5
    entry_window_cycles: int = 7
    max_entries_per_hour: int = 12
    exit_confirm_cycles: int = 2
    exit_import_w: int = 1000
    min_device_charge_w: int = 50
    hold_charge_w: int = 25

    @property
    def held_charge_w(self):
        """The smallest charge a charging device keeps: ``hold_charge_w``, never above the entry minimum, at least 1 W."""

        return max(1, min(self.hold_charge_w, self.min_device_charge_w))

    @property
    def entry_window(self):
        """Window length, never shorter than the count it must contain."""

        return max(1, self.entry_confirm_cycles, self.entry_window_cycles)

    @property
    def exit_window(self):
        """The exit count's window: the same readings, never shorter than the count."""

        return max(1, self.exit_confirm_cycles, self.entry_window_cycles)


@dataclass(frozen=True)
class ChargeDirectionState:
    """What the direction decision carries between cycles.

    ``entry_window`` holds the most recent entry observations, newest last,
    trimmed to the configured window. ``entries`` holds the times charging was
    entered, kept only for the trailing hour the rate limit looks at.
    ``exit_window`` holds, while charging, whether each reading since the
    charge began showed no surplus left, newest last.
    """

    charging: bool = False
    entry_window: tuple = ()
    entries: tuple = ()
    exit_window: tuple = ()


@dataclass(frozen=True)
class ChargeDirectionDecision:
    charging: bool
    state: ChargeDirectionState
    reason: str
    rate_limited: bool = False


def _recent_entries(entries, now):
    return tuple(t for t in entries if now - t < SECONDS_PER_HOUR)


def _record_entry_observation(previous, observed, settings):
    """Append one entry observation, trimmed to the configured window."""

    window = (previous.entry_window + (bool(observed),))[-settings.entry_window:]
    return replace(previous, entry_window=window)


def charge_entries_within_limit(entries, now, settings):
    """``(recent, allowed)``: the entry times of the trailing hour, and whether the hourly limit leaves one now.

    The one count of ``max_entries_per_hour``: the direction decision reads it,
    and so does the full-charge assist taking its AC input back after failed
    cycles returned it, which enters a charge outside this decision.
    """

    recent = _recent_entries(entries, now)
    return recent, len(recent) < max(1, settings.max_entries_per_hour)


def _entry_rate_limited(state, now, settings):
    """Whether the hourly entry limit leaves no entry to take right now."""

    return not charge_entries_within_limit(state.entries, now, settings)[1]


def _entry_confirmed(state, settings):
    """Whether the window holds enough observations to enter charging."""

    confirmed = sum(1 for item in state.entry_window if item)
    return confirmed >= max(1, settings.entry_confirm_cycles)


def charge_thresholds_w(start_w, stop_w, charge_target_w):
    """The charge band's edges, ``(start_w, stop_w)``, with the grid target a charge settles on.

    A charge settles the meter at its target, so one asking for more export
    than the stop threshold would charge nothing, or discharge, on a surplus
    between the two. The stop threshold then is that export, and the start
    threshold at least that export plus the configured band (start less stop):
    a charge starts only on a surplus that leaves something to charge, and
    ends once none is left. Any other target leaves the band as configured.
    """

    export_w = max(0, -charge_target_w)
    if export_w <= stop_w:
        return start_w, stop_w
    return max(start_w, export_w + start_w - stop_w), export_w


def decide_charge_direction(
    previous,
    *,
    charging_possible,
    commanded_total_w,
    desired_total_w,
    filtered_load_w,
    now,
    settings,
    observe=True,
):
    """Decide whether the system charges this cycle.

    ``commanded_total_w`` is the ramped total the loop is holding and answers
    "is the discharge side done"; ``desired_total_w`` is the same total before
    the ramp and answers "is there still a surplus to absorb". Each question
    gets the quantity that can answer it.

    ``charging_possible`` collapses every permission axis into one answer. When
    it is false the decision is always "not charging": the way back is never
    blocked by a threshold, a counter or a rate limit, because failing closed on
    the *return* path would leave hardware drawing from the grid.

    ``observe`` false says this cycle's meter reading was already observed: no
    entry observation is recorded and no charge is entered on it. Nor is it
    counted towards a charge's exit; a charge is held on it, and still ended
    at once by an import of at least ``exit_import_w``, or, with
    ``exit_confirm_cycles`` 1, by any reading without surplus.

    A charge reading no surplus left (``desired_total_w`` at or above minus the
    stop threshold) that its count does not end yet is held with
    ``REASON_EXIT_CONFIRMING``: the caller keeps its devices in charge mode.
    """

    entries = _recent_entries(previous.entries, now)

    if not charging_possible:
        return ChargeDirectionDecision(
            charging=False,
            state=ChargeDirectionState(False, (), entries),
            reason=REASON_NOT_POSSIBLE,
        )

    if previous.charging:
        if settings.exit_import_w > 0 and filtered_load_w >= settings.exit_import_w:
            return ChargeDirectionDecision(
                charging=False,
                state=ChargeDirectionState(False, (), entries),
                reason=REASON_LEFT_LARGE_IMPORT,
            )
        # Inclusive on purpose: a desired total sitting exactly on the band's
        # lower edge means the charge has wound down to the stop threshold, and
        # a strict comparison would keep it going one more cycle. Boundaries are
        # where an "immediate" exit quietly stops being immediate.
        no_surplus = desired_total_w >= -settings.stop_w
        exit_window = previous.exit_window
        if settings.exit_confirm_cycles > 1 and observe:
            exit_window = (exit_window + (no_surplus,))[-settings.exit_window:]
        confirmed = (
            no_surplus
            if settings.exit_confirm_cycles <= 1
            else sum(1 for item in exit_window if item) >= settings.exit_confirm_cycles
        )
        if confirmed:
            return ChargeDirectionDecision(
                charging=False,
                state=ChargeDirectionState(False, (), entries),
                reason=REASON_LEFT_BELOW_STOP,
            )
        return ChargeDirectionDecision(
            charging=True,
            state=replace(previous, entries=entries, exit_window=exit_window),
            reason=REASON_EXIT_CONFIRMING if no_surplus else REASON_HELD,
        )

    if not observe:
        return ChargeDirectionDecision(
            charging=False,
            state=ChargeDirectionState(False, previous.entry_window, entries),
            reason=REASON_HELD,
        )

    # Not charging: the discharge side must already be at its floor, and the
    # surplus it could not absorb must exceed the start threshold. Each cycle is
    # one observation; a cycle that fails is recorded as such rather than
    # discarding the window.
    observed = commanded_total_w <= 0 and filtered_load_w <= -settings.start_w
    observing = _record_entry_observation(
        ChargeDirectionState(False, previous.entry_window, entries),
        observed,
        settings,
    )
    window = observing.entry_window

    if not _entry_confirmed(observing, settings):
        return ChargeDirectionDecision(
            charging=False,
            state=observing,
            reason=REASON_CONFIRMING if observed else REASON_HELD,
        )

    if _entry_rate_limited(observing, now, settings):
        # Never silent: reaching this means the thresholds do not fit the
        # installation, and the caller logs it as such.
        return ChargeDirectionDecision(
            charging=False,
            state=ChargeDirectionState(False, window, entries),
            reason=REASON_ENTRY_RATE_LIMITED,
            rate_limited=True,
        )

    return ChargeDirectionDecision(
        charging=True,
        state=ChargeDirectionState(True, (), entries + (now,)),
        reason=REASON_ENTERED,
    )


# How many consecutive cycles a commanded charge may produce no measured AC
# input before it is worth saying so. The hardware probe measured ~4.5 s from
# command to actual charging, so at the default 5 s loop this is roughly six
# times the latency it has to beat -- long enough that a device's own ramp, a
# rounded-down reading or one stale telemetry frame cannot trip it.
CHARGE_SILENCE_CYCLES = 6


def count_silent_charge_cycles(
    previous_count, *, commanded_w, measured_w, online, charging_status=0
):
    """Count cycles where a commanded charge shows no sign of happening.

    A model whose catalogue entry claims an AC charge path it does not have
    fails quietly: the command is accepted, nothing flows, and the surplus keeps
    leaving. Nothing here changes a target -- the count exists so that failure
    is visible rather than silent.

    Two witnesses, and either one clears the count. ``gridInputPower`` is the
    measurement; ``acStatus`` is what the device says it is doing, and the probe
    established that status rather than the written mode is what proves a
    direction was taken. A device reporting one but not the other is charging,
    so demanding both would warn about a charge that works.
    """

    if not online:
        return 0
    if safe_int(commanded_w, 0) >= 0:
        return 0
    if safe_int(measured_w, 0) > 0:
        return 0
    if safe_int(charging_status, 0) == AC_STATUS_CHARGING:
        return 0
    return max(0, safe_int(previous_count, 0)) + 1


def resolve_max_charge_power_w(device_config, state=None, rated_w=0):
    """Highest AC charge power for one device.

    Precedence is the contract, not the values: a reported ceiling of 0 is a
    refusal and wins over everything. Otherwise an explicit setting wins,
    capped by the device's ceiling -- the one it reports, or its model rating
    when it reports none -- and without a setting that ceiling is the result.

    It deliberately does **not** fall back to the output limit. Feeding out and
    drawing in are different paths with different ratings — a SolarFlow 800 Pro 2
    reports an 800 W output limit and a 1000 W charge ceiling — and the reason
    the two are not interchangeable is physical: an inverter's output adds to the
    house current on a circuit whose breaker sits upstream of the injection
    point, while a charge is drawn through that breaker and protected by it.

    A device that reports no ceiling at all falls back to ``rated_w``, the
    rating its identified model carries in the catalogue. That is a figure for
    known hardware, not a guess: the controller asks only for devices already
    permitted to charge, which requires a resolved model with an AC charge
    path. A device that reports 0 has refused a charge, and neither the rating
    nor an explicit setting overrides that; Zendure-HA reads a reported 0 as a
    zero charge limit too. With no report and no rating, the device charges
    nothing unless ``max_charge_power_w`` is set. A reported ceiling above the
    rating is not believed: the rating caps it, as no installation limit
    stands behind it by default (owner 2026-11-13).
    """

    explicit = getattr(device_config, "max_charge_power_w", 0) or 0
    try:
        explicit = int(explicit)
    except (TypeError, ValueError):
        explicit = 0

    rated = safe_int(rated_w, 0, minimum=0)
    raw_reported = None if state is None else getattr(state, "charge_max_limit_w", None)
    if raw_reported is None:
        ceiling = rated
    else:
        ceiling = safe_int(raw_reported, 0, minimum=0)
        if rated > 0:
            ceiling = min(ceiling, rated)

    if raw_reported is not None and ceiling <= 0:
        return 0

    if explicit > 0:
        # The operator may go below the device's ceiling freely; above it the
        # device decides, because it is the one that has to accept the command.
        return min(explicit, ceiling) if ceiling > 0 else explicit

    return ceiling


def charge_headroom_weight(state, device_config, capability):
    """Return absorbable energy in weighted units, mirroring the discharge side.

    ``usable_battery_weight`` weights a discharge by the energy above the floor;
    a charge is weighted by the energy still missing below the ceiling. Same
    shape, opposite end — but not the same safety, which is why the guards here
    are explicit rather than inherited from the arithmetic.

    A device with no battery reads as "below the floor" on the discharge side
    and is skipped by accident. The same arithmetic here reads as "completely
    empty" and would hand it the whole charge, so battery presence is taken from
    telemetry the way the full-charge assist takes it.

    Whether a pack is being drained by something outside the EMS is a separate
    question — a permission, not a quantity — and it is answered by the caller,
    which knows whether this EMS is already charging the device. Answering it
    here ended a running charge on a single noisy sample.
    """

    if capability and not capability.can_charge:
        return 0

    if safe_int(getattr(state, "pack_num", 0), 0, minimum=0) <= 0:
        return 0

    if state.max_soc <= 0:
        return 0

    headroom_percent = max(0, state.max_soc - state.soc)
    if headroom_percent <= 0:
        return 0

    return max(0, get_device_battery_kwh(device_config) * headroom_percent / 100)


def unreported_charge_inputs(state, profile):
    """What a device leaves unsaid that a charge cannot do without.

    Each one refuses every charge for as long as it lasts, and none of them is
    the device saying no: a report without ``packNum`` has not reported an
    absent battery, one without ``socSet`` has not reported a full one, and a
    product nobody can identify is not a model without an AC charge path. A
    refusal the device does make -- a confirmed zero packs, a reported zero
    charge limit, a full pack -- is not listed here.
    """

    missing = []
    if battery_presence(state) == BATTERY_UNKNOWN:
        missing.append(REFUSAL_PACK_COUNT_UNREPORTED)
    if safe_float(getattr(state, "max_soc", 0), 0.0) <= 0:
        missing.append(REFUSAL_MAX_SOC_UNREPORTED)
    if profile is None:
        missing.append(REFUSAL_MODEL_UNIDENTIFIED)
    return tuple(missing)


# How much more a pack may deliver than the device feeds out before the
# difference is someone else's. The standby floor runs the inverter at a few
# dozen watts, where its own consumption is of the same order as the output. A
# judgement rather than a measurement, like ``MIN_DEVICE_CHARGE_W``: an
# off-grid socket or a second inverter on the pack draws far more than this.
OWN_DRAIN_MARGIN_W = 60


# The smallest share worth putting a device into charge mode for. Below this a
# charge buys nothing and costs something: the device changes AC direction for a
# trickle, and a draw this small may not register in ``gridInputPower`` at all,
# which is both the confirmation metric and what ``ac_charge_not_delivered``
# watches — so a share below it can raise a warning about a charge that is
# working as well as it ever could.
#
# The design folded ``min_charge_power_w`` away on the argument that the band's
# lower edge already *is* the smallest commanded charge. That holds for one
# device and breaks for a fleet: the edge bounds the total, and the total is
# then split. It is the default of ``ac_charge_control.min_device_charge_w``,
# and half of it of ``hold_charge_w``: a SolarFlow 800 Pro 2 delivered a 25 W
# charge, 5 W of a 10 W one and nothing of 5 W (2026-12-01).
MIN_DEVICE_CHARGE_W = 50
HOLD_CHARGE_W = MIN_DEVICE_CHARGE_W // 2


def _minimum_share_w(index, charging_now, min_share_w, hold_w):
    if charging_now is not None and index < len(charging_now) and charging_now[index]:
        return hold_w
    return min_share_w


def allocate_charge_targets(
    total_charge_w,
    states,
    device_configs,
    capabilities,
    chargeable,
    ceilings,
    charging_now=None,
    min_share_w=MIN_DEVICE_CHARGE_W,
    hold_w=HOLD_CHARGE_W,
):
    """Split a positive charge total into signed per-device targets.

    Returns negative watts per device — the controller's sign convention — and
    reuses the same weighted allocation primitive the discharge side uses, so
    there is one allocator with two weight functions rather than two allocators.

    A small total is **concentrated** rather than spread: shares below
    ``min_share_w`` (``ac_charge_control.min_device_charge_w``) are dropped and re-allocated to devices that can use
    them, down to a single device if need be. Six devices taking 21 W each is six
    direction changes buying nothing; one device taking 126 W is one that works.

    ``ceilings`` are the per-device limits the controller resolved, with the
    model rating and any transport bound applied; there is no second way to
    arrive at one here.

    ``charging_now`` marks devices already charging. They keep their place
    until their share falls below ``hold_w`` (``ac_charge_control.hold_charge_w``), so a total that hovers
    around the point where a share crosses the minimum does not move a relay
    out and back in every few cycles.
    """

    weights = []
    limits = []
    for index, state in enumerate(states):
        device_config = device_configs[index]
        capability = capabilities[index] if index < len(capabilities) else None
        if not chargeable[index]:
            weights.append(0)
            limits.append(0)
            continue
        weights.append(charge_headroom_weight(state, device_config, capability))
        limits.append(max(0, safe_int(ceilings[index], 0)))

    total = max(0, total_charge_w)
    allocation = weighted_limited_allocation(total, weights, limits)

    # Drop the smallest unusable share and let the primitive redistribute, until
    # every remaining share is worth taking or only one device is left. Keeping
    # the last one even when it is under the minimum is deliberate: refusing it
    # would leave the surplus unabsorbed while the direction still says charge,
    # which is the windup the floor exists to prevent.
    while sum(1 for value in allocation if value > 0) > 1:
        under = [
            index
            for index, value in enumerate(allocation)
            if 0 < value < _minimum_share_w(index, charging_now, min_share_w, hold_w)
        ]
        if not under:
            break
        smallest = min(under, key=lambda index: allocation[index])
        weights[smallest] = 0
        allocation = weighted_limited_allocation(total, weights, limits)

    return [-int(round(value)) for value in allocation]


__all__ = [
    "REASON_NOT_POSSIBLE",
    "REASON_HELD",
    "REASON_CONFIRMING",
    "REASON_ENTERED",
    "REASON_LEFT_BELOW_STOP",
    "REASON_EXIT_CONFIRMING",
    "REASON_LEFT_LARGE_IMPORT",
    "REASON_ENTRY_RATE_LIMITED",
    "REFUSAL_PACK_COUNT_UNREPORTED",
    "REFUSAL_MAX_SOC_UNREPORTED",
    "REFUSAL_MODEL_UNIDENTIFIED",
    "unreported_charge_inputs",
    "ChargeDirectionSettings",
    "ChargeDirectionState",
    "ChargeDirectionDecision",
    "decide_charge_direction",
    "MIN_DEVICE_CHARGE_W",
    "HOLD_CHARGE_W",
    "OWN_DRAIN_MARGIN_W",
    "resolve_max_charge_power_w",
    "charge_headroom_weight",
    "allocate_charge_targets",
]

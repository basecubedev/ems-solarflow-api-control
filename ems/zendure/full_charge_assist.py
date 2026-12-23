# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Battery full-charge assist: Zendure Max-SoC (``socSet``) raised to 100 % until the firmware reports ``socLimit == 1``.

The controller's part of the assist, as a mixin of :class:`ems.controller.EMSController`:
when an assist is due and starts, the PV-first and AC phases, the ceilings it
puts on a device, its claim on the AC role, completion, abort and the restore
of the device's own Max-SoC and AC mode. Its state lives in
:mod:`ems.state_store`. Only a Zendure device takes part.
"""

import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from ems import config as cfg
from ems.ac_charge_control import charge_entries_within_limit
from ems.charge_record import CHARGE_EXIT_FINAL, ChargeRecord, FOUND_EXIT_ATTEMPTS
from ems.logging_utils import log_event
from ems.models import BATTERY_PRESENT
from ems.mqtt_control.dispatch import WriteDispatchStatus
from ems.power_direction import AC_MODE_INPUT, AC_MODE_OUTPUT, in_ac_input_direction, out_of_charge
from ems.state_store import (
    BatteryFullChargeStateStore,
    full_charge_assist_ac_from,
    full_charge_assist_solar_phase,
)
from ems.target_control import ControlLimitExplanation, battery_presence, pv_power
from ems.winter_reserve import MIN_SOC_UNMANAGED
from ems.zendure.runtime_intents import (
    DeviceRuntimeIntent,
    DeviceRuntimeRole,
    PRIORITY_MAINTENANCE,
    ac_input_intent,
)


FULL_CHARGE_ASSIST_REASON = "battery_full_charge_assist"


FULL_CHARGE_ASSIST_RESTORE_REASON = "battery_full_charge_assist_restore"


@dataclass
class FullChargeAssistCharge:
    """The assist's grid charge on one device, on a transport's charge record.

    No transport has this charge on record -- the assist writes it through
    the state reconciler -- so the controller keeps the same
    :class:`~ems.charge_record.ChargeRecord` for it, bounded as a transport's
    is for a charge only grid draw shows, and counts the exits it sent since a
    cycle with control on last found the charge held over a known ``acMode``:
    after a switch-off, by its restore over an unknown ``acMode``, or while
    cycles fail. That cap bounds the exits to a charge the device still shows.
    """

    record: ChargeRecord
    exits: int = 0

    def charge_exit_exhausted(self):
        """Whether the charge is the device's: its exits spent on grid draw alone, a window ago."""

        return self.record.exit_exhausted(time.monotonic())

    def release_charge_record(self):
        """The charge is not the EMS's from here; the record stays, closed."""

        self.record.release()


class ZendureFullChargeAssist:
    """The full-charge assist's methods of the controller; see the module docstring."""

    def build_battery_full_charge_store(self):
        if not cfg.BASE_DIR:
            return None

        try:
            return BatteryFullChargeStateStore(
                cfg.battery_full_charge_state_database_path()
            )
        except Exception as e:
            log_event(
                logging.WARNING,
                "battery_full_charge_state_store_unavailable",
                error=e
            )
            return None

    def full_charge_assist_exit_due(self, dev):
        """Whether the full-charge assist's own grid charge on ``dev`` is owed its exit now.

        The assist starts its charge through the state reconciler, so no
        transport has it on record, and with control off no reconciler writes:
        the charge ran on unwatched to a full battery and left the device in AC
        input. The owner's answer of 2026-10-10 ends it like any charge the EMS
        started, so the controller keeps the record a transport keeps
        (:class:`~ems.charge_record.ChargeRecord`). While control is on and
        the EMS holds the assist's charge -- state reconciliation allowed, the
        assist's ``acMode=1`` gone out or shown in a report under its claim
        (:meth:`full_charge_assist_held`), and the assist claiming the device
        with a setpoint, or claiming acMode 2 back, as its restore and an
        assist without its AC mode do -- the charge is on record at the
        assist's setpoint, and the record reads
        every fresh report, as a transport's does, so a clamp shown before the
        exit counts as the assist's. It reads the report before the claim puts
        the charge back on it, so an exit the device took ends the charge
        there (R14-3), and the claim does so only over a report with a known
        ``acMode``. With control on, a field the report does not carry causes
        no write (R17-1): over a report without a known ``acMode`` the running
        assist's claim holds the device only while the report shows it
        charging (``acStatus``) and otherwise writes nothing and leaves output
        control to the regulator, holding only the direction while the charge
        is on record (:meth:`full_charge_assist_intent`), and either way the
        record is left as it is -- not closed, since the charge may run on,
        and not put back on record, so an exit already out stands with its
        count; the exits still owed go out at a switch-off or a stop. After
        ``FOUND_EXIT_ATTEMPTS`` exits that only grid draw followed the charge
        is the device's, as on a transport's record
        (:meth:`leave_charge_shown_by_draw_alone`, R16-2).
        The record stays for the process once made, closed once nothing holds
        the charge: the device's AC input is then attributable
        (:meth:`ac_input_attributable`), its only exit the record's (R16-1).
        Each restore cycle with a fresh report --
        the reconciler writes acMode 2 in it -- counts as the charge's exit,
        whether that write reached the device or not, so at worst the first
        exit after a switch-off waits one resend window. A device that leaves
        the charge during the restore is released and not put back on record
        by it; one that takes the restore ends it. Over a report without a
        known ``acMode`` the reconciler writes nothing (K10), so the restore
        is owed this exit as after a switch-off, ``FOUND_EXIT_ATTEMPTS`` times
        at most (:meth:`confirm_full_charge_assist_ac_restore`); a cycle
        without a fresh report keeps the count, so an offline spell gives that
        restore no fresh three exits (K24). While failed
        cycles return the charges the record only reads the reports: the
        release is the one exit then, on its window and cap. Once control is off,
        the record is owed the exit, sent again once per resend window until
        the device reports it left the charge or shows a setpoint the assist
        never wrote, which is someone else's charge. Two things differ from a
        transport's record: a report of ``inputLimit`` 0 counts as no setpoint
        shown, since a report without one reads as 0 too, and after
        ``FOUND_EXIT_ATTEMPTS`` exits each time control goes off the charge is
        left to the device, so a firmware protection charge that shows no
        setpoint is not written to for good. An unreachable device
        gets the exit when it answers again. The record outlives the assist
        completing or being aborted while control is off; the assist, still
        due, goes on once control is back. A charge from before a restart with
        control off was never on this record: neither the running assist nor
        its restore claims the device while control is off, so it is any AC
        input found after a start (:meth:`unproven_charge_exit`), sent that
        exit where the EMS could have charged the device and otherwise left to
        it (R14-1).
        """

        if not getattr(dev, "supports_state_reconciliation", True):
            return False
        fresh = self.device_online.get(dev.name, True)
        state = self.last_states.get(dev.name) if fresh else None
        charge = self.full_charge_assist_charges.get(dev.name)
        if charge is not None and state is not None:
            self.observe_full_charge_assist_charge(charge, state)
            self.leave_charge_shown_by_draw_alone(dev, state, charge)
        if not self.control_switched_off(dev):
            if charge is not None and self.charges_returned_after_failed_cycles():
                return False
            held = self.full_charge_assist_held(dev, state)
            if held is None:
                if charge is not None and not self.full_charge_assist_stands_down(dev):
                    charge.release_charge_record()
                return False
            setpoint_w, restoring = held
            created = charge is None
            if created:
                charge = FullChargeAssistCharge(record=ChargeRecord())
                self.full_charge_assist_charges[dev.name] = charge
                charge.record.charge_sent(setpoint_w)
            if state is None:
                return False
            if created:
                self.observe_full_charge_assist_charge(charge, state)
            if not self.ac_mode_known(state):
                return (
                    restoring
                    and charge.exits < FOUND_EXIT_ATTEMPTS
                    and charge.record.exit_due(time.monotonic())
                )
            if restoring:
                charge.record.exit_sent(time.monotonic())
            else:
                charge.record.charge_sent(setpoint_w)
            charge.exits = 0
            return False
        if charge is None or state is None:
            return False
        return (
            charge.exits < FOUND_EXIT_ATTEMPTS
            and charge.record.exit_due(time.monotonic())
        )

    def full_charge_assist_held(self, dev, state):
        """``(setpoint, restoring)`` the EMS holds on ``dev``, or None.

        Only a charge the assist entered: its ``acMode=1`` went out, or a report
        showed ``acMode`` 1 under its claim, which is when it owes the restore of
        ``acMode`` (:meth:`update_full_charge_assist_ac_pending`). A claim that
        entered no AC input -- over an unknown ``acMode`` or ``inputLimit``, or
        behind a shut gate -- holds no charge.
        """

        if not self.device_state_writes_allowed(dev):
            return None
        store = self.battery_full_charge_store
        record = store.get_device_state(dev.name) if store else None
        if not record or not record.get("ac_mode_restore_pending"):
            return None
        intent = self.full_charge_assist_intent(dev)
        if intent is None:
            return None
        if intent.desired_ac_mode == AC_MODE_OUTPUT:
            return self.full_charge_assist_ac_charge_power(), True
        if intent.reason == FULL_CHARGE_ASSIST_REASON and intent.setpoint_w is not None:
            return intent.setpoint_w, False
        return None

    def full_charge_assist_stands_down(self, dev):
        """Whether the running assist can write nothing on ``dev`` for a report without a field it needs.

        Its charge record is left as it is then (R17-1): nothing was written,
        and the charge may run on. While that record is open the assist's
        claim holds the direction (:meth:`full_charge_assist_intent`).
        """

        store = self.battery_full_charge_store
        record = store.get_device_state(dev.name) if store else None
        return bool(record and record.get("full_charge_assist_active")) and (
            self.full_charge_assist_held_by(dev, record=record) == "fields_not_reported"
        )

    def full_charge_assist_holds_direction(self, dev):
        """Whether the running assist holds ``dev``'s direction only: it stands down, its charge open on record.

        Its claim then writes no ``acMode`` and keeps every claim below it
        from writing one (:meth:`full_charge_assist_intent`), and the device
        takes no regulator charge (:meth:`device_charge_allowed`).
        """

        charge = self.full_charge_assist_charges.get(dev.name)
        return (
            charge is not None
            and charge.record.open
            and self.full_charge_assist_stands_down(dev)
        )

    def full_charge_assist_charge_held(self, dev):
        """Whether the assist's charge on ``dev`` is on the controller's record, its exit still owed.

        The record :meth:`full_charge_assist_exit_due` keeps: open until the
        device reports it left the charge, and owed no exit once
        ``FOUND_EXIT_ATTEMPTS`` went out while control was off.
        """

        charge = self.full_charge_assist_charges.get(dev.name)
        return (
            charge is not None
            and charge.record.open
            and charge.exits < FOUND_EXIT_ATTEMPTS
        )

    def observe_full_charge_assist_charge(self, charge, state):
        """Let the assist's charge record read one fresh report, as a transport's does.

        A report without an ``inputLimit`` reads as 0 here, which is also the
        setpoint of a charge ended by it, so 0 counts as no setpoint shown.
        """

        charge.record.observe(
            state, setpoint_reported=bool(getattr(state, "input_limit_w", 0))
        )

    def end_full_charge_assist_charge(self, dev, control_enabled):
        """Send the exit to idle that ends the assist's charge, whatever the transport's window says.

        The window is the assist's record's (:meth:`full_charge_assist_exit_due`),
        and the transport keeps no record of this charge, so its unconditional
        exit is the one that carries the whole set. As on a transport's record,
        an exit the device answered, accepted or not, opens the window, and one
        that never reached it is due again at once.
        """

        written = self.write_target(dev, 0, CHARGE_EXIT_FINAL)
        fields = {
            "device": dev.name,
            "charge": FULL_CHARGE_ASSIST_REASON,
            **(self.charge_supervision_ended_by(dev, control_enabled) or {}),
        }
        if not self.note_full_charge_assist_exit(dev, written):
            log_event(
                logging.WARNING,
                "ac_charge_end_failed",
                delivered=False,
                **fields,
            )
            return
        write_reason = getattr(written, "reason", None)
        if getattr(written, "status", None) is WriteDispatchStatus.WITHHELD:
            log_event(
                logging.INFO,
                "ac_charge_end_withheld",
                write_reason=write_reason,
                **fields,
            )
        elif not written:
            log_event(
                logging.WARNING,
                "ac_charge_end_failed",
                delivered=True,
                write_reason=write_reason,
                **fields,
            )
        else:
            log_event(logging.INFO, "ac_charge_ended_on_disable", **fields)

    def note_full_charge_assist_exit(self, dev, written):
        """Count an exit sent to the assist's charge; return whether it reached the transport.

        As on a transport's record, an exit the device answered, accepted or
        not, opens the resend window, and one that never reached it
        (``written is False``) is due again at once.
        """

        if written is False:
            return False
        charge = self.full_charge_assist_charges[dev.name]
        charge.record.exit_sent(time.monotonic())
        charge.exits += 1
        return True

    def full_charge_assist_claims(self, dev):
        """Whether the claim on ``dev`` this cycle is the full-charge assist's or its restore's.

        Every such claim keeps the device from a charge of the regulator's:
        it takes the device out of output control, or, as the direction hold,
        makes it ineligible (:meth:`device_charge_allowed`).
        """

        intent = self.runtime_intents.get(dev.name)
        return intent is not None and intent.reason in (
            FULL_CHARGE_ASSIST_REASON,
            FULL_CHARGE_ASSIST_RESTORE_REASON,
        )

    def full_charge_assist_config(self):
        """The assist's settings: the cycle's, once it began, as the runtime state held them then.

        One reading per cycle, as the clock (``full_charge_assist_clock``): a
        dashboard write between the claim and the caps would otherwise hand
        one cycle two plans.
        """

        if self.full_charge_assist_settings_now is not None:
            return self.full_charge_assist_settings_now
        return cfg.full_charge_assist_settings(self.runtime_state)

    def full_charge_assist_enabled(self):
        return bool(self.full_charge_assist_config().get("enabled", False))

    def full_charge_assist_has_battery(self, dev, state):
        """Return True only for telemetry-confirmed battery-backed devices."""

        return battery_presence(state) == BATTERY_PRESENT

    def parse_assist_timestamp(self, value):
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(value)
        except (TypeError, ValueError):
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=datetime.now().astimezone().tzinfo)
        return parsed.astimezone(datetime.now().astimezone().tzinfo)

    def due_day_reached(self, now, next_due_at):
        """Whether ``now`` is on or after the local day the assist falls due.

        The assist starts at midnight of that day, whatever the SoC, so the
        battery keeps its charge through the night and takes the day's PV
        before ``force_time`` lets it charge from AC
        (:func:`~ems.state_store.full_charge_assist_ac_from`).
        """

        return bool(next_due_at) and now.date() >= next_due_at.date()

    def should_start_full_charge_assist(self, record, state, now):
        if record.get("full_charge_assist_active"):
            return False, None
        if record.get("restore_pending"):
            return False, None
        if record.get("ac_mode_restore_pending"):
            return False, None
        if int(state.soc_limit) == 1:
            return False, None

        config = self.full_charge_assist_config()
        next_due_at = self.parse_assist_timestamp(record.get("next_due_at"))
        if next_due_at is None:
            return False, None

        if self.due_day_reached(now, next_due_at):
            return True, "full_charge_assist_forced"

        window = timedelta(
            days=cfg.safe_int(config.get("assist_window_days"), 7, minimum=0)
        )
        due_soon = next_due_at is None or next_due_at <= now + window
        if (
            due_soon
            and float(state.soc) >= cfg.safe_int(
                config.get("assist_start_soc"),
                80,
                minimum=0
            )
        ):
            return True, "full_charge_assist_started"

        return False, None

    def full_charge_assist_feature_transition(self, now):
        store = self.battery_full_charge_store
        if not store:
            return {
                "current_enabled": self.full_charge_assist_enabled(),
                "first_enable": False,
                "reenabled": False,
            }

        current_enabled = self.full_charge_assist_enabled()
        previous_enabled = store.get_full_charge_feature_enabled_state()
        transition = {
            "current_enabled": current_enabled,
            "first_enable": previous_enabled is None and current_enabled,
            "reenabled": previous_enabled is False and current_enabled,
        }
        store.set_full_charge_feature_enabled_state(current_enabled, now)
        transition["reenabled_at"] = store.full_charge_reenabled_at()
        return transition

    def maybe_seed_full_charge_schedule(
        self,
        dev,
        state,
        record,
        now,
        interval_days,
        feature_transition
    ):
        """Give ``dev`` a schedule, assuming its battery was recently full, when it has none or an old one.

        A device without one gets it at its first report with a battery while
        the assist is on, whether that is the cycle the assist was switched
        on or a later one: a device unreadable or without a battery then, or
        set up afterwards, would otherwise wait for a full charge of its own
        before the assist ever fell due. Switched on again, every device gets
        a new one, so a due date from before is not charged at once; a device
        that misses that cycle, or still restores the assist it was switched
        off in, gets it at its first report after, as long as its last full
        charge is older than the switch-on. A switch-on stored ahead of the
        clock is the time the renewed schedule counts from, so it is renewed
        once, not every cycle until the clock passes it.
        """

        store = self.battery_full_charge_store
        if not store or not feature_transition.get("current_enabled"):
            return record, False
        if store.full_charge_has_pending_state(record):
            return record, False

        first_enable = feature_transition.get("first_enable")
        reenabled_at = feature_transition.get("reenabled_at")
        last_full = self.parse_assist_timestamp(record.get("last_full_charge_at"))
        renew = feature_transition.get("reenabled") or (
            reenabled_at is not None and last_full is not None and last_full < reenabled_at
        )
        if not renew and (record.get("last_full_charge_at") or record.get("next_due_at")):
            return record, False

        if renew:
            event_type = "full_charge_assist_reenabled_schedule_seeded"
            message = (
                "Full-charge assist schedule seeded from re-enable; "
                "assuming battery was recently full."
            )
        else:
            event_type = "full_charge_assist_initial_state_seeded"
            message = (
                "Initial full-charge assist schedule seeded from "
                + ("first enable" if first_enable else "the report of a device without one")
                + "; assuming battery was recently full."
            )
        record = store.seed_full_charge_schedule(
            dev.name,
            now,
            interval_days,
            event_type=event_type,
            message=message,
            state=state,
            full_at=max(now, reenabled_at) if renew and reenabled_at is not None else now
        )
        log_event(
            logging.INFO,
            event_type,
            device=dev.name,
            next_due_at=record.get("next_due_at")
        )
        return record, True

    def abort_full_charge_assist_disabled(self, dev, state, record, now):
        if not record.get("full_charge_assist_active"):
            return record
        if self.full_charge_assist_enabled():
            return record

        ac_restore_pending = bool(record.get("ac_mode_restore_pending"))
        record = self.battery_full_charge_store.update_device_state(
            dev.name,
            now,
            full_charge_assist_active=False,
            restore_pending=True,
            max_soc_request_pending=True,
            ac_input_request_pending=False,
            ac_mode_restore_pending=ac_restore_pending,
        )
        self.battery_full_charge_store.log_event(
            dev.name,
            "full_charge_assist_aborted_disabled",
            now,
            state=state
        )
        log_event(
            logging.INFO,
            "full_charge_assist_aborted_disabled",
            device=dev.name,
            ac_mode_restore_pending=ac_restore_pending
        )
        return record

    def process_battery_full_charge_assist(
        self,
        dev,
        state,
        now,
        feature_transition
    ):
        """Track and advance EMS full-charge assist for fresh telemetry.

        The assist writes ``socSet`` alone. ``minSoc`` stays with the SoC
        reconcile while it runs: the assist needs no floor to reach Max-SoC,
        and writing the configured ``min_soc`` here fought winter's target once
        per loop and raised it without a look at the SoC (K15).

        Its restore over a report without ``socSet`` cannot be written (K20)
        and stays owed, holding no device out of output control meanwhile
        (:meth:`full_charge_assist_intent`): the configured ``max_soc`` goes
        out at the first report that carries ``socSet``. A due assist starts
        only where a state reconciler may write (K25): behind a shut gate
        nothing it needs could go out, so it stays due until the gate opens,
        and on a transport without state reconciliation it never starts.
        """

        store = self.battery_full_charge_store
        if not store:
            return

        config = self.full_charge_assist_config()
        interval_days = cfg.safe_int(
            config.get("interval_days"),
            28,
            minimum=1
        )
        has_battery = self.full_charge_assist_has_battery(dev, state)
        record = store.record_observation(
            dev.name,
            state,
            has_battery,
            now,
            interval_days
        )

        if not has_battery:
            return

        if record.get("full_charge_assist_active") and int(state.soc_limit) == 1:
            record = store.mark_assist_completed(
                dev.name,
                now,
                interval_days
            )
            store.log_event(
                dev.name,
                "full_charge_assist_completed",
                now,
                state=state
            )
            log_event(
                logging.INFO,
                "full_charge_assist_completed",
                device=dev.name,
                soc=state.soc,
                soc_limit=state.soc_limit
            )

        record = self.abort_full_charge_assist_disabled(dev, state, record, now)

        record = store.get_device_state(dev.name, now)

        if record.get("full_charge_assist_active"):
            write_ok = self.apply_soc_limits(
                dev,
                state,
                desired_min_soc=MIN_SOC_UNMANAGED,
                desired_max_soc=100,
                reason=FULL_CHARGE_ASSIST_REASON
            )
            if write_ok:
                store.update_device_state(
                    dev.name,
                    now,
                    max_soc_request_pending=False
                )
            return

        if record.get("restore_pending"):
            write_ok = self.apply_soc_limits(
                dev,
                state,
                desired_min_soc=MIN_SOC_UNMANAGED,
                desired_max_soc=dev.max_soc,
                reason=FULL_CHARGE_ASSIST_RESTORE_REASON
            )
            if write_ok:
                store.update_device_state(
                    dev.name,
                    now,
                    restore_pending=False,
                    max_soc_request_pending=False
                )
                store.log_event(
                    dev.name, "full_charge_assist_soc_restored", now, state=state
                )
            record = store.get_device_state(dev.name, now)

        record, seeded = self.maybe_seed_full_charge_schedule(
            dev,
            state,
            record,
            now,
            interval_days,
            feature_transition
        )
        if seeded:
            return

        if (
            feature_transition.get("current_enabled")
            and self.full_charge_assist_held_by(dev, state, record) is None
        ):
            start, event_type = self.should_start_full_charge_assist(
                record,
                state,
                now
            )
            if start:
                ac_charge_mode = bool(config.get("enable_ac_charge_mode", True))
                record = store.mark_assist_started(
                    dev.name,
                    now,
                    ac_charge_mode
                )
                store.log_event(dev.name, event_type, now, state=state)
                ac_from = (
                    full_charge_assist_ac_from(record, config.get("force_time"))
                    if ac_charge_mode
                    else None
                )
                log_event(
                    logging.INFO,
                    event_type,
                    device=dev.name,
                    soc=state.soc,
                    next_due_at=record.get("next_due_at"),
                    ac_charge_mode=ac_charge_mode,
                    ac_from=ac_from.isoformat() if ac_from is not None else None
                )

                write_ok = self.apply_soc_limits(
                    dev,
                    state,
                    desired_min_soc=MIN_SOC_UNMANAGED,
                    desired_max_soc=100,
                    reason=FULL_CHARGE_ASSIST_REASON
                )
                if write_ok:
                    store.update_device_state(
                        dev.name,
                        now,
                        max_soc_request_pending=False
                    )

    def full_charge_assist_held_by(self, dev, state=None, record=None):
        """What keeps the assist from writing what it needs to ``dev`` now, or None.

        ``transport_state_reconciliation_unsupported`` on a transport without
        state reconciliation (MQTT control), where nothing the assist needs
        ever goes out; ``state_writes_not_allowed`` while a state write gate is
        shut or control is switched off (K25); ``fields_not_reported`` while
        the report lacks a field the assist still has to write
        (:meth:`full_charge_assist_field_unreported`). The assist's start, its
        claim and its waiting status read this. ``state`` and ``record``
        default to the device's last report and its assist record.
        """

        if not getattr(dev, "supports_state_reconciliation", True):
            return "transport_state_reconciliation_unsupported"
        if not self.device_state_writes_allowed(dev):
            return "state_writes_not_allowed"
        if state is None:
            state = self.last_states.get(dev.name)
        if record is None and self.battery_full_charge_store:
            record = self.battery_full_charge_store.get_device_state(dev.name)
        if state is not None and self.full_charge_assist_field_unreported(
            dev, state, record
        ):
            return "fields_not_reported"
        return None

    def full_charge_assist_field_unreported(self, dev, state, record):
        """Whether ``state`` lacks a field the assist still has to write.

        Nothing is written over a field the report does not carry: ``socSet``
        (K20), until the assist's ``socSet=1000`` went out, and with its AC
        charge mode ``acMode`` (K10) and ``inputLimit``, which go out together
        or not at all, until it entered AC input. A start has all of them to
        write. While the charge it entered runs and the report shows it -- a
        known ``acMode``, or without one a charging ``acStatus`` -- nothing is
        owed here: that charge is the EMS's own, on the record a switch-off or
        a stop ends it by (:meth:`full_charge_assist_charge_open`). A report
        that shows it neither way holds the device for nothing the assist
        could write (R17-1). Once the device left it, the fields are owed
        again as for an assist that never entered (R14-3).
        """

        running = bool(record and record.get("full_charge_assist_active"))
        if (
            running
            and record.get("ac_mode_restore_pending")
            and (self.ac_mode_known(state) or in_ac_input_direction(state))
            and self.full_charge_assist_charge_open(dev, state)
        ):
            return False
        if (
            not running or record.get("max_soc_request_pending")
        ) and not self.state_field_known(dev, state, "socSet", "max_soc_reported"):
            return True
        return self.full_charge_assist_ac_charge_mode() and not (
            self.ac_mode_known(state)
            and self.state_field_known(
                dev, state, "inputLimit", "input_limit_reported"
            )
        )

    def full_charge_assist_charge_open(self, dev, state):
        """Whether the charge the assist entered on ``dev`` still runs.

        By its record, as last observed: :meth:`full_charge_assist_exit_due`
        reads each report before the assist's claim puts the charge back on
        it, so an exit the device took ends it there. The record stays,
        closed, for the life of the process, so only a process that never had
        one -- after a restart -- lets ``state`` decide: the charge runs
        unless the report shows the device out of it.
        """

        charge = self.full_charge_assist_charges.get(dev.name)
        if charge is None:
            return not out_of_charge(state)
        return charge.record.open

    def full_charge_assist_max_soc(self, dev):
        """``100`` while an assist owns ``socSet`` for ``dev``, else ``None``."""

        store = self.battery_full_charge_store
        if not store:
            return None
        record = store.get_device_state(dev.name)
        if record and record.get("full_charge_assist_active"):
            return 100
        return None

    def confirm_full_charge_assist_ac_restore(self, dev, state, intent, now):
        """Settle the assist's ``acMode`` restore once the device shows it done.

        A report of ``acMode`` 2 settles it. Over an unknown mode nothing writes
        ``acMode`` (K10), and the device may still sit in the assist's AC input,
        so the restore is the exit to idle on the assist's charge record
        (:meth:`full_charge_assist_exit_due`). That record reads this cycle's
        report first, then decides: settled once the device reported it left
        after an exit, or, once ``FOUND_EXIT_ATTEMPTS`` exits went out and the
        last one's resend window has passed with the device still in the
        charge, left to the device, as after a switch-off, and the record
        closes. Until then the claim
        keeps the device out of output control; after it, nothing does. A
        transport without state reconciliation never had the assist's
        ``acMode`` written, so a restore owed there -- from before the device
        moved to it -- is settled at once, unwritten.
        """

        if not self.battery_full_charge_store:
            return
        if intent.desired_ac_mode != AC_MODE_OUTPUT or intent.reason not in (
            FULL_CHARGE_ASSIST_REASON,
            FULL_CHARGE_ASSIST_RESTORE_REASON,
        ):
            return

        record = self.battery_full_charge_store.get_device_state(dev.name, now)
        if not record or not record.get("ac_mode_restore_pending"):
            return

        event = "full_charge_assist_ac_mode_restored"
        if not getattr(dev, "supports_state_reconciliation", True):
            event = "full_charge_assist_ac_mode_restore_settled"
            log_event(
                logging.INFO,
                event,
                device=dev.name,
                reason="transport_state_reconciliation_unsupported",
            )
        elif self.ac_mode_known(state):
            if int(state.ac_mode) != AC_MODE_OUTPUT:
                return
        else:
            charge = self.full_charge_assist_charges.get(dev.name)
            if charge is None:
                return
            self.observe_full_charge_assist_charge(charge, state)
            left = charge.record.open
            if left and (
                charge.exits < FOUND_EXIT_ATTEMPTS
                or not charge.record.exit_window_passed(time.monotonic())
            ):
                return
            if left:
                charge.release_charge_record()
            event = "full_charge_assist_ac_mode_restore_settled"
            log_event(
                logging.WARNING if left else logging.INFO,
                event,
                device=dev.name,
                reason="ac_mode_not_reported",
                exits=charge.exits,
                **({"left_to": "device"} if left else {}),
            )

        self.battery_full_charge_store.update_device_state(
            dev.name,
            now,
            ac_mode_restore_pending=False
        )
        self.battery_full_charge_store.log_event(
            dev.name,
            event,
            now,
            state=state
        )

    def full_charge_assist_ac_charge_power(self):
        default = cfg.BATTERY_FULL_CHARGE_ASSIST_DEFAULTS["ac_charge_power"]
        return cfg.safe_int(
            self.full_charge_assist_config().get("ac_charge_power", default),
            default,
            minimum=0
        )

    def full_charge_assist_ac_charge_mode(self):
        """Whether an active assist charges from AC now.

        Its AC mode on, and its charge not held back after failed cycles
        returned it (:meth:`assist_ac_input_withheld`): the reconciler would
        put the charge back in every cycle that reaches it, against the
        release once per resend window (R1-1).
        """

        return bool(
            self.full_charge_assist_config().get("enable_ac_charge_mode", True)
        ) and not self.assist_ac_input_withheld()

    def full_charge_assist_takes_pv_only(self, dev, record=None, now=None):
        """Whether a running assist charges ``dev``'s battery from its own PV alone now.

        Before ``force_time`` on the day it started, and for its whole run
        without its AC charge mode
        (:func:`~ems.state_store.full_charge_assist_solar_phase`): the PV goes
        into the battery without the losses of feeding it out and charging the
        battery back from AC (owner 2026-11-15). The assist claims nothing
        then; the device stays in output control under the ceiling of
        :meth:`full_charge_assist_caps`. Not while the assist cannot write what
        it needs (:meth:`full_charge_assist_held_by`): then the device is in
        output control like any other. Nor while it still owes ``acMode`` 2
        back, whose claim stands until the device reports it; the phase says
        so itself, for the dashboard and diagnose alike.
        """

        store = self.battery_full_charge_store
        if not store:
            return False
        if record is None:
            record = store.get_device_state(dev.name)
        if not record or not record.get("has_battery"):
            return False
        if self.full_charge_assist_held_by(dev, record=record) is not None:
            return False
        return full_charge_assist_solar_phase(
            record, self.full_charge_assist_config(), now or self.full_charge_assist_clock()
        )

    def full_charge_assist_clock(self):
        """The wall clock the assist's phase is read at: the cycle's, once it began.

        One reading per cycle, so the claim and the ceiling of one cycle agree:
        read twice, a cycle that crossed ``force_time`` between them left the
        device without the PV ceiling and without the AC claim, and handed it
        the house load from its battery.
        """

        return self.full_charge_assist_now or datetime.now().astimezone()

    def full_charge_assist_caps(self, states, now=None):
        """Each device's ceiling while its assist takes the battery's charge from PV alone.

        ``None`` for a device it does not hold so. One it holds feeds out only
        its PV above the charge ceiling it reports, the most its battery is
        taken to accept. In winter that is nothing, and all of its PV is
        offered to the battery; a summer PV above the ceiling still reaches the
        house instead of being curtailed. A device that reports no ceiling
        feeds out nothing, and one that reports 0 refuses a charge and passes
        all its PV through. The split offers no more of its PV than that, so
        the other devices cover the rest (:func:`calculate_targets`).
        """

        now = now or self.full_charge_assist_clock()
        caps = []
        for dev, state in zip(self.devices, states):
            if not self.full_charge_assist_takes_pv_only(dev, now=now):
                caps.append(None)
                continue
            ceiling = getattr(state, "charge_max_limit_w", None)
            caps.append(0 if ceiling is None else max(0, round(pv_power(state) - ceiling)))
        return caps

    @staticmethod
    def explain_full_charge_assist_ceilings(explanation, assist_caps, held):
        """Name the assist's PV ceiling as a limit of its own, not as battery care's.

        The split sees one merged cap per device and calls every binding one
        battery care's; a device ``held`` binds on the assist's ceiling instead.
        """

        if not held:
            return
        for limit in explanation.limits:
            if limit.name != "battery_care" or not limit.active:
                continue
            caps = json.loads(limit.value)
            caps = [None if i in held else cap for i, cap in enumerate(caps)]
            limit.value = json.dumps(caps)
            limit.active = any(cap is not None for cap in caps)
        explanation.limits.append(
            ControlLimitExplanation(
                "full_charge_assist_solar",
                True,
                json.dumps([
                    cap if i in held else None for i, cap in enumerate(assist_caps)
                ]),
                "devices in the full-charge assist's PV phase feed out only "
                "their PV above the charge ceiling they report",
            )
        )

    def full_charge_assist_intent(self, dev, below=None):
        """Return the assist's claim on ``dev``, or None when it has none.

        An assist without its AC mode leaves the direction alone, except where
        it put the device into AC input before its AC mode was switched off
        (AR-1), or while failed cycles hold its charge back: it claims
        ``acMode`` 2 back, as its restore does, until the device reports it.
        While cycles fail neither claim asks for ``acMode``: the reconciler
        keeps no window, and the release after failed cycles is the way out,
        on its record's window and cap. A restore of ``socSet`` alone claims
        nothing while the device's report does not carry ``socSet``: it cannot
        be written there (K20) and waits in the store for a report that does,
        so it holds no device out of output control in the meantime. Nor does
        any restore while the state write gate is shut (K22) or control is
        switched off (R14-1, off is off): neither ``socSet`` nor ``acMode=2``
        nor the exit to idle can go out then, and the restore stays owed in
        the store until the EMS may write it again. A device in AC input after
        a restart is then any AC input found after a start. A running
        assist claims nothing while it cannot write what it needs
        (:meth:`full_charge_assist_held_by`): behind that gate or with control
        switched off (K25), on a transport without state reconciliation, or
        over a report without a field it still has to write. It stays active
        in the store and claims the device again once it can. Over such a
        report while its charge is still open on the controller's record it
        holds the direction instead (:meth:`full_charge_assist_holds_direction`),
        as the regulator's charge claim does: no ``acMode`` of its own, at its
        priority, so no claim below it -- a role the operator set included --
        writes ``acMode`` over the unknown mode into the charge on record
        (R17-1). Output control it leaves as ``below``, the best of the other
        claims (:meth:`resolve_device_claims`), has it: the regulator's under
        the default claim, nobody's under an operator park (R19-2).
        """

        store = self.battery_full_charge_store
        if not store:
            return None

        record = store.get_device_state(dev.name)
        if not record or not record.get("has_battery"):
            return None

        restore_ac_mode = (
            AC_MODE_OUTPUT
            if record.get("ac_mode_restore_pending")
            and not self.charges_returned_after_failed_cycles()
            else None
        )

        state_writes_allowed = self.device_state_writes_allowed(dev)

        if record.get("full_charge_assist_active"):
            if self.full_charge_assist_holds_direction(dev):
                return DeviceRuntimeIntent(
                    device=dev.name,
                    role=DeviceRuntimeRole.AC_INPUT,
                    reason=FULL_CHARGE_ASSIST_REASON,
                    desired_ac_mode=None,
                    output_control_allowed=(
                        below is None or below.output_control_allowed
                    ),
                    priority=PRIORITY_MAINTENANCE
                )
            if self.full_charge_assist_held_by(dev, record=record) is not None:
                return None
            if self.full_charge_assist_takes_pv_only(dev, record):
                return None
            if self.full_charge_assist_ac_charge_mode():
                return ac_input_intent(
                    dev.name,
                    FULL_CHARGE_ASSIST_REASON,
                    setpoint_w=self.full_charge_assist_ac_charge_power(),
                    priority=PRIORITY_MAINTENANCE
                )

            return DeviceRuntimeIntent(
                device=dev.name,
                role=DeviceRuntimeRole.AC_OUTPUT,
                reason=FULL_CHARGE_ASSIST_REASON,
                desired_ac_mode=restore_ac_mode,
                output_control_allowed=False,
                priority=PRIORITY_MAINTENANCE
            )

        if (
            record.get("ac_mode_restore_pending")
            or (
                record.get("restore_pending")
                and getattr(self.last_states.get(dev.name), "max_soc_reported", True)
            )
        ) and state_writes_allowed:
            return DeviceRuntimeIntent(
                device=dev.name,
                role=DeviceRuntimeRole.AC_OUTPUT,
                reason=FULL_CHARGE_ASSIST_RESTORE_REASON,
                desired_ac_mode=restore_ac_mode,
                output_control_allowed=False,
                priority=PRIORITY_MAINTENANCE
            )

        return None

    def update_full_charge_assist_ac_pending(self, dev, intent, write_ok, now):
        """Settle the assist's AC input request, and owe the way back from it.

        The restore of ``acMode`` is owed once the reconciler's ``acMode=1``
        went out or the report shows ``acMode`` 1 under the assist's claim
        (``write_ok``, :meth:`reconcile_ac_mode_intent`), not when the assist
        starts. A write whose answer was an error or never came is owed too:
        the device may have carried it out. One it refused costs one exit to
        idle at most, since the next report shows ``acMode`` 2 and closes the
        record that exit opened. An assist that entered no AC input owes none,
        nor does one on a transport without state reconciliation, where no
        ``acMode`` goes out. It is owed again when the assist took the device
        back into AC input after its AC mode was off for a while.
        """

        if (
            not write_ok
            or not self.battery_full_charge_store
            or intent.reason != FULL_CHARGE_ASSIST_REASON
        ):
            return

        record = self.battery_full_charge_store.get_device_state(dev.name, now)
        if not record:
            return

        changes = {}
        if record.get("ac_input_request_pending"):
            changes["ac_input_request_pending"] = False
        if (
            intent.desired_ac_mode == AC_MODE_INPUT
            and getattr(dev, "supports_state_reconciliation", True)
            and not record.get("ac_mode_restore_pending")
        ):
            changes["ac_mode_restore_pending"] = True
        if changes:
            self.battery_full_charge_store.update_device_state(
                dev.name, now, **changes
            )

    def end_assist_ac_input_withhold(self):
        """Give a running full-charge assist its AC input back, within the hourly entry limit.

        Each time the hold after a failed-cycle release ends while an assist
        with its AC mode runs is one entry into AC input, counted against the
        regulator's ``max_charge_entries_per_hour``: three failed cycles and
        three that ran through, over and over, took the input back every six
        cycles (K24). While the trailing hour leaves no entry, the hold stays,
        said once as ``full_charge_assist_ac_input_rate_limited``.
        """

        if self.full_charge_assist_takes_ac_input():
            now = time.monotonic()
            settings = self.charge_settings()
            entries, allowed = charge_entries_within_limit(
                self.assist_reentries, now, settings
            )
            self.assist_reentries = entries
            if not allowed:
                if not self.assist_reentry_rate_limited:
                    self.assist_reentry_rate_limited = True
                    log_event(
                        logging.WARNING,
                        "full_charge_assist_ac_input_rate_limited",
                        entries_last_hour=len(entries),
                        max_entries_per_hour=settings.max_entries_per_hour,
                    )
                return
            self.assist_reentries = entries + (now,)
        self.assist_reentry_rate_limited = False
        self.cycles_through_since_release = None

    def full_charge_assist_takes_ac_input(self):
        """Whether a running full-charge assist with its AC mode on holds any device.

        One that still takes its battery's charge from PV alone
        (:meth:`full_charge_assist_takes_pv_only`) holds none yet.
        """

        store = self.battery_full_charge_store
        if not store or not self.full_charge_assist_config().get(
            "enable_ac_charge_mode", True
        ):
            return False
        now = self.full_charge_assist_clock()
        return any(
            record.get("full_charge_assist_active")
            and not self.full_charge_assist_takes_pv_only(dev, record, now)
            for dev, record in (
                (dev, store.get_device_state(dev.name) or {}) for dev in self.devices
            )
        )

    def assist_ac_input_withheld(self):
        """Whether the full-charge assist still takes no AC input after failed cycles returned it.

        From the release until ``CYCLE_FAILURES_BEFORE_CHARGE_RELEASE`` cycles
        in a row have run through, as many as failed before it, and longer
        while the hourly entry limit leaves no entry
        (:meth:`end_assist_ac_input_withhold`). Taken back after the first
        cycle that ran through, the AC input went in and out every fourth
        cycle under three failures and one pass (R1b); the regulator's charge
        waits for its entry confirmation instead.
        """

        return (
            self.charges_returned_after_failed_cycles()
            or self.cycles_through_since_release is not None
        )

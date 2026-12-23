# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The AC role of a Zendure device: ``acMode`` and the ``inputLimit`` of an ``ac_input`` charge.

The controller's part of the runtime AC intent, as a mixin of
:class:`ems.controller.EMSController`: whether a device's AC mode is known, the
reconciliation of ``acMode`` against the winning intent claim
(:mod:`ems.zendure.runtime_intents`), and the AC charge power an ``ac_input``
role asks for, bounded by what the device can take. Only a Zendure device
has an AC role.
"""

import logging

from ems import config as cfg
from ems.logging_utils import log_event
from ems.mqtt_control.dispatch import WriteDispatchStatus
from ems.power_direction import AC_MODE_INPUT, AC_MODE_OUTPUT
from ems.property_writes import write_device_properties


class ZendureAcRole:
    """The AC role's methods of the controller; see the module docstring."""

    def ac_mode_intent_log_fields(self, dev, state, intent):
        return {
            "device": dev.name,
            "current_ac_mode": (
                state.ac_mode if getattr(state, "ac_mode_reported", True) else None
            ),
            "desired_ac_mode": intent.desired_ac_mode,
            "runtime_role": intent.role.value,
            "reason": intent.reason,
            "ac_status": state.ac_status,
            "soc": state.soc,
            "soc_limit": state.soc_limit,
            "output_w": state.output,
            "pack_input_w": state.pack_in,
            "output_pack_w": state.pack_out,
        }

    @staticmethod
    def ac_mode_known(state):
        """Whether ``state`` reports ``acMode`` as 1 or 2; anything else is unknown (K10)."""

        return bool(getattr(state, "ac_mode_reported", True)) and cfg.safe_int(
            getattr(state, "ac_mode", 0), 0
        ) in (AC_MODE_INPUT, AC_MODE_OUTPUT)

    def reconcile_ac_mode_intent(self, dev, state, intent):
        """Write acMode only when telemetry differs from desired runtime intent.

        A mode the report does not carry, or one other than 1 or 2, is unknown:
        only a role the operator set is written over it (K10, owner decision
        2026-10-12). Any other claim writes nothing, said once per device until
        the mode is known again. Such a claim's ``acMode=1`` goes out only with
        the charge power it commands: over an ``inputLimit`` the report does not
        carry it is not written (:meth:`reconcile_runtime_ac_charge_power`).

        Returns whether the device may be in the claimed mode: True when there
        is nothing to write or the report already shows it, and when the write
        went out, whatever its answer -- an error or a timeout can follow a
        write the device carried out, as a transport's record of a charge
        assumes. False when nothing was sent: an unknown mode or ``inputLimit``,
        a shut gate, or a device with no way to write it.
        :meth:`update_full_charge_assist_ac_pending` owes the way back from the
        assist's ``acMode=1`` on it.
        """

        if not self.state_reconciliation_supported(dev, "ac_mode_intent"):
            return True

        if intent.desired_ac_mode is None:
            return True

        fields = self.ac_mode_intent_log_fields(dev, state, intent)
        current_ac_mode = int(state.ac_mode)
        desired_ac_mode = int(intent.desired_ac_mode)
        known = self.ac_mode_known(state)

        if known:
            self.ac_mode_unknown.discard(dev.name)
            if current_ac_mode == desired_ac_mode:
                log_event(
                    logging.DEBUG,
                    "ac_mode_intent_unchanged",
                    **fields
                )
                return True
        elif not intent.operator_role:
            if dev.name not in self.ac_mode_unknown:
                self.ac_mode_unknown.add(dev.name)
                log_event(
                    logging.WARNING,
                    "unknown_ac_mode",
                    **fields
                )
            return False

        if (
            desired_ac_mode == AC_MODE_INPUT
            and intent.commands_charge
            and not intent.operator_role
            and not self.state_field_known(
                dev, state, "inputLimit", "input_limit_reported"
            )
        ):
            return False

        if not self.device_state_writes_allowed(dev):
            log_event(
                logging.INFO,
                "dry_run_ac_mode_intent_write",
                **{
                    **fields,
                    **self.state_write_gate_fields(dev),
                }
            )
            return False

        try:
            ok = write_device_properties(
                dev,
                {"acMode": desired_ac_mode},
                reason="ac_mode_intent",
                field="acMode",
                error_event="write_ac_mode_intent_error",
                log_fields=fields
            )

            if not ok:
                return getattr(ok, "status", None) is not WriteDispatchStatus.REJECTED

            log_event(
                logging.INFO,
                "write_ac_mode_intent",
                **fields
            )
            return True

        except Exception as e:
            log_event(
                logging.WARNING,
                "write_ac_mode_intent_error",
                **{
                    **fields,
                    "error": e,
                }
            )
            return True

    def runtime_ac_charge_setpoint(self, device_name, raw_value):
        """Return the operator's entered AC charge power, or None.

        None means no value is commanded: an invalid entry leaves the existing
        inputLimit alone rather than guessing one.
        """

        if isinstance(raw_value, bool):
            log_event(
                logging.WARNING,
                "runtime_ac_charge_power_invalid",
                device=device_name,
                value=raw_value,
                reason="not_integer"
            )
            return None

        try:
            desired = int(str(raw_value).strip(), 10)
        except (TypeError, ValueError):
            log_event(
                logging.WARNING,
                "runtime_ac_charge_power_invalid",
                device=device_name,
                value=raw_value,
                reason="not_integer"
            )
            return None

        if desired < 0:
            log_event(
                logging.WARNING,
                "runtime_ac_charge_power_invalid",
                device=device_name,
                value=raw_value,
                reason="negative"
            )
            return None

        return desired

    def device_maximum_charge(self, dev, state):
        """``(watts, reason)``: the inputLimit an AC input without a power of its own holds.

        The device's charge ceiling (:meth:`device_charge_ceiling_w`), so AC
        charging runs at the device's maximum (owner 2026-11-13), and no
        reason; 0, a park in AC input, where it is none, with the reason: a
        model the catalogue does not identify or list as AC chargeable, whose
        maximum the EMS does not pick, as it does not charge it from surplus,
        and a device that refuses a charge or names no ceiling. Leaving
        inputLimit alone kept whatever the device last held -- the full-charge
        assist's 600 W on a 1000 W SolarFlow 800 Pro 2.
        """

        profile = self.device_charge_profile(dev)
        if not self.device_model_supports_charge(dev, profile):
            return 0, "model_not_ac_chargeable"
        ceiling = self.device_charge_ceiling_w(dev, state, profile)
        if ceiling <= 0:
            return 0, self.charge_ceiling_unknown_reason(state)
        return ceiling, None

    def name_ac_input_maximum_unknown(self, dev, reason):
        """Say once per device and reason why an AC input without a power is held at 0 W.

        Said where the 0 W holds or goes out, not behind a shut gate, and again
        once the device has held another claim or a maximum in between
        (:meth:`reconcile_runtime_ac_charge_power`).
        """

        if self.ac_input_maximum_unknown.get(dev.name) == reason:
            return
        self.ac_input_maximum_unknown[dev.name] = reason
        log_event(
            logging.WARNING,
            "ac_input_maximum_unknown",
            device=dev.name,
            reason=reason,
            pinned_profile=getattr(dev, "hardware_profile", None),
            reported_product=getattr(dev, "observed_product", None),
            input_limit_w=0,
        )

    def reconcile_runtime_ac_charge_power(self, dev, state, intent):
        """Write inputLimit when runtime AC input intent requests a new value.

        Over an ``inputLimit`` the report does not carry only the operator's
        charge power is written, as only the operator's role is over an
        unknown ``acMode`` (K10, K20), and written whatever its value: a
        missing field reads as 0, which is no sign the device holds 0. Any
        other claim's charge power and its ``acMode=1`` go out together or not
        at all: neither over an unknown ``inputLimit``, and the power not over
        an unknown ``acMode``, where the mode cannot be written either.
        """

        if not self.state_reconciliation_supported(dev, "runtime_ac_charge_power"):
            return True

        held_at_zero = None
        if intent.at_device_maximum:
            desired_input_limit, held_at_zero = self.device_maximum_charge(dev, state)
        else:
            desired_input_limit = intent.setpoint_w
        if held_at_zero is None:
            self.ac_input_maximum_unknown.pop(dev.name, None)
        if desired_input_limit is None:
            return True

        input_limit_known = self.state_field_known(
            dev, state, "inputLimit", "input_limit_reported"
        )
        if not intent.operator_role and not (
            input_limit_known and self.ac_mode_known(state)
        ):
            return False

        current_input_limit = cfg.safe_int(
            getattr(state, "input_limit_w", 0),
            0,
            minimum=0
        )
        fields = {
            "device": dev.name,
            "current_input_limit_w": current_input_limit,
            "desired_input_limit_w": desired_input_limit,
            "runtime_role": intent.role.value,
            "reason": intent.reason,
            "ac_mode": state.ac_mode,
            "ac_status": state.ac_status,
        }

        unchanged = input_limit_known and current_input_limit == desired_input_limit
        if not unchanged and not self.device_state_writes_allowed(dev):
            log_event(
                logging.INFO,
                "runtime_ac_charge_power_write_skipped",
                **{
                    **fields,
                    **self.state_write_gate_fields(dev),
                }
            )
            return False

        if held_at_zero:
            self.name_ac_input_maximum_unknown(dev, held_at_zero)
        if unchanged:
            log_event(
                logging.DEBUG,
                "runtime_ac_charge_power_unchanged",
                **fields
            )
            return True

        try:
            ok = write_device_properties(
                dev,
                {"inputLimit": desired_input_limit},
                reason="runtime_ac_charge_power",
                field="inputLimit",
                error_event="runtime_ac_charge_power_write_error",
                log_fields=fields
            )

            if not ok:
                return False

            log_event(
                logging.INFO,
                "runtime_ac_charge_power_changed",
                **fields
            )
            return True

        except Exception as e:
            log_event(
                logging.WARNING,
                "runtime_ac_charge_power_write_error",
                **{
                    **fields,
                    "error": e,
                }
            )
            return False

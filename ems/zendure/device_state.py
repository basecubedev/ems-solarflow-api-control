# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The state the EMS keeps on a Zendure device besides its power: ``minSoc``/``socSet``, ``smartMode``/``gridOffMode`` and the device settings.

The controller's state reconciliation, as a mixin of
:class:`ems.controller.EMSController`: the SoC limits it writes (and the
``minSoc`` the winter plan raises), the firmware modes it keeps, the runtime
device state an operator set, and light, fan, buzzer and battery heating
(:mod:`ems.zendure.device_settings`). Every write here passes the state
reconciliation gate (``device_state_writes_allowed``). Only a Zendure device
is reconciled.
"""

import logging

from ems import config as cfg
from ems.logging_utils import log_event
from ems.models import BATTERY_ABSENT
from ems.power_direction import AC_MODE_OUTPUT
from ems.property_writes import write_device_properties
from ems.target_control import battery_presence, firmware_recovery_or_ac_charge_active
from ems.winter_policies import MAX_RAISE_ABOVE_SOC
from ems.winter_reserve import MIN_SOC_UNMANAGED
from ems.zendure import device_settings


class ZendureDeviceState:
    """The state reconciliation's methods of the controller; see the module docstring."""

    def reconcile_device_state_limits(self, dev, state, winter_active, now):
        """Periodic SoC/mode reconcile for one device.

        An active full-charge assist owns ``socSet``; writing the configured
        ``max_soc`` here flipped it back and let the firmware report
        ``socLimit == 1`` below 100 %, which completed the assist early.
        ``minSoc`` is this reconcile's alone, an assist or not: winter's
        target, or where winter plans nothing the configured ``min_soc``,
        both held to the raise rule.
        """

        desired_min_soc, _ = self.winter.reconciliation_target(
            dev,
            state,
            winter_active,
            now
        )

        self.apply_soc_limits(
            dev,
            state,
            desired_min_soc=desired_min_soc,
            desired_max_soc=self.full_charge_assist_max_soc(dev)
        )

        self.apply_device_modes(dev, state)

    def apply_soc_limits(
        self,
        dev,
        state,
        desired_min_soc=None,
        desired_max_soc=None,
        reason="soc_reconcile"
    ):
        """Write the bounds of the SoC window that differ from the report, and only those.

        ``minSoc`` is what ``min_soc_to_write`` allows; ``MIN_SOC_UNMANAGED``
        as ``desired_min_soc`` leaves it alone. ``socSet`` is
        ``desired_max_soc``, or the configured ``max_soc``, and is not written
        over a ``socSet`` the report does not carry (K20); a call that wanted
        only that write then returns False. A bound the report already shows
        is not sent again with the other: an unchanged ``minSoc`` written
        onto the SoC is what makes an 800 Pro 2 draw from the grid (K21).
        """

        if not self.state_reconciliation_supported(dev, "soc_limits"):
            return True

        if battery_presence(state) == BATTERY_ABSENT:
            log_event(
                logging.DEBUG,
                "soc_limits_not_applicable",
                device=dev.name,
                reason="no_battery"
            )
            return True

        configured_max_soc = cfg.safe_soc_limit(dev.max_soc)
        effective_min_soc = self.min_soc_to_write(dev, state, desired_min_soc)
        effective_max_soc = (
            cfg.safe_soc_limit(
                cfg.safe_int(desired_max_soc, configured_max_soc, minimum=0)
            )
            if desired_max_soc is not None
            else configured_max_soc
        )

        max_soc_known = effective_max_soc <= 0 or self.state_field_known(
            dev, state, "socSet", "max_soc_reported"
        )
        managed = effective_min_soc > 0 or (effective_max_soc > 0 and max_soc_known)
        changes = {}
        written = {}
        if effective_min_soc > 0 and int(state.min_soc) != int(effective_min_soc):
            changes["minSoc"] = int(effective_min_soc * 10)
            written["min_soc"] = effective_min_soc
        if (
            effective_max_soc > 0
            and max_soc_known
            and int(state.max_soc) != int(effective_max_soc)
        ):
            changes["socSet"] = int(effective_max_soc * 10)
            written["max_soc"] = effective_max_soc
            written["max_soc_property"] = "socSet"

        if not managed:
            return max_soc_known

        if not changes:

            log_event(
                logging.DEBUG,
                "soc_limits_unchanged",
                device=dev.name,
                reason=reason
            )

            return True

        if not self.device_state_writes_allowed(dev):
            log_event(
                logging.INFO,
                "dry_run_soc_limits",
                device=dev.name,
                **written,
                reason=reason,
                **self.state_write_gate_fields(dev)
            )
            return False

        try:

            ok = write_device_properties(
                dev,
                changes,
                reason="soc_limits",
                field="/".join(changes),
                error_event="write_soc_limits_error",
                log_fields={**written, "reason": reason}
            )

            if not ok:
                return False

            log_event(
                logging.INFO,
                "write_soc_limits",
                device=dev.name,
                **written,
                reason=reason
            )
            return True

        except Exception as e:

            log_event(
                logging.WARNING,
                "write_soc_limits_error",
                device=dev.name,
                **written,
                reason=reason,
                error=e
            )
            return False

    def min_soc_to_write(self, dev, state, desired_min_soc):
        """The ``minSoc`` a SoC write may carry, or 0 to leave it alone.

        Nothing is written over a ``minSoc`` the report does not carry. A
        ``desired_min_soc`` is winter mode's target, which winter holds to the
        raise rule itself, with its policy's lead. The configured ``min_soc``
        is held to the same rule (``cfg.winter_min_soc_raise_limit`` with
        ``MAX_RAISE_ABOVE_SOC``): a raise is written once it leads the SoC by
        at most that and does not land on it, a lowering at once (K15).
        """

        configured = cfg.safe_soc_limit(dev.min_soc)
        if desired_min_soc is None and configured > MIN_SOC_UNMANAGED:
            if not self.state_field_known(dev, state, "minSoc", "min_soc_reported"):
                return MIN_SOC_UNMANAGED
        if not getattr(state, "min_soc_reported", True):
            return MIN_SOC_UNMANAGED
        if desired_min_soc is not None:
            return cfg.safe_soc_limit(
                cfg.safe_int(desired_min_soc, MIN_SOC_UNMANAGED, minimum=0)
            )

        held = cfg.safe_soc_limit(
            cfg.winter_min_soc_raise_limit(
                configured,
                state.min_soc,
                getattr(state, "soc", None),
                MAX_RAISE_ABOVE_SOC
            )
        )
        self.log_min_soc_raise_waiting(dev, state, configured, held)
        return held

    def log_min_soc_raise_waiting(self, dev, state, target, held):
        """Say when a configured raise starts to wait for the battery, then quietly."""

        if held == target:
            self.min_soc_raise_waiting.pop(dev.name, None)
            return

        starts = self.min_soc_raise_waiting.get(dev.name) != target
        self.min_soc_raise_waiting[dev.name] = target
        log_event(
            logging.INFO if starts else logging.DEBUG,
            "min_soc_raise_waits_for_battery",
            device=dev.name,
            current_soc=getattr(state, "soc", None),
            current_min_soc=state.min_soc,
            target_min_soc=target
        )

    def apply_device_modes(self, dev, state):
        """Apply device operating modes if required.

        ``gridOffMode`` is not one of them: the runtime ``offgrid_socket_mode``
        owns it (``apply_runtime_device_state``); a second writer here flipped
        it back every reconcile interval. ``smartMode`` is not written over a
        value the report does not carry (K20).
        """

        if not self.state_reconciliation_supported(dev, "device_modes"):
            return

        properties = {}
        fields = {
            "device": dev.name
        }

        if (
            cfg.RECONCILE_SMART_MODE
            and dev.smart_mode is not None
            and self.state_field_known(dev, state, "smartMode", "smart_mode_reported")
            and int(state.smart_mode) != int(dev.smart_mode)
        ):
            properties["smartMode"] = int(dev.smart_mode)
            fields["smart_mode"] = dev.smart_mode

        if (
            int(state.ac_mode) != AC_MODE_OUTPUT
            or firmware_recovery_or_ac_charge_active(state)
        ):
            log_event(
                logging.INFO,
                "ac_mode_firmware_control_observed",
                device=dev.name,
                ac_mode=state.ac_mode,
                ac_status=state.ac_status,
                soc=state.soc,
                min_soc=state.min_soc,
                soc_limit=state.soc_limit,
                output_w=state.output,
                pack_input_w=state.pack_in,
                output_pack_w=state.pack_out
            )

        if not properties:

            log_event(
                logging.DEBUG,
                "device_modes_unchanged",
                device=dev.name
            )

            return

        if not self.device_state_writes_allowed(dev):
            fields.update(self.state_write_gate_fields(dev))

            log_event(
                logging.INFO,
                "dry_run_device_modes",
                **fields
            )
            return

        try:
            ok = write_device_properties(
                dev,
                properties,
                reason="device_modes",
                field=",".join(properties),
                error_event="write_device_modes_error",
                log_fields=fields
            )

            if not ok:
                return

            log_event(
                logging.INFO,
                "write_device_modes",
                **fields
            )

        except Exception as e:

            log_event(
                logging.WARNING,
                "write_device_modes_error",
                device=dev.name,
                error=e
            )

    def warn_legacy_grid_off_mode(self, dev, runtime_mode):
        """Say once when a config ``grid_off_mode`` no longer decides anything.

        The runtime ``offgrid_socket_mode`` owns ``gridOffMode``. An install
        that set the old config key keeps its runtime value, so the operator is
        told which one applies and where to change it.
        """

        legacy = getattr(dev, "grid_off_mode", None)
        if legacy is None or dev.name in self._legacy_grid_off_mode_warned:
            return
        legacy_mode = cfg.offgrid_socket_mode_for(legacy)
        if legacy_mode == runtime_mode:
            return
        self._legacy_grid_off_mode_warned.add(dev.name)
        log_event(
            logging.WARNING,
            "legacy_grid_off_mode_ignored",
            device=dev.name,
            config_grid_off_mode=legacy,
            config_mode=legacy_mode,
            runtime_mode=runtime_mode,
            hint=(
                "set the offgrid socket in the dashboard or with "
                f"emsctl.py device {dev.name} offgrid {legacy_mode}"
            ),
        )

    def apply_runtime_device_state(self, dev, state):
        """Apply runtime-state device intents through safe reconciliation.

        Runtime defaults seed ``offgrid_socket_mode`` for every device, so no
        stored value marks the operator's choice: ``gridOffMode`` is never
        written over a value the report does not carry (K20).
        """

        if not self.state_reconciliation_supported(dev, "runtime_device_state"):
            return

        if not self.runtime_state:
            return

        desired_offgrid_socket_mode = self.runtime_state.get_device(
            dev.name,
            "offgrid_socket_mode",
            None
        )

        if desired_offgrid_socket_mode is None:
            return

        desired_offgrid_socket_mode = str(
            desired_offgrid_socket_mode
        ).strip().lower()

        if desired_offgrid_socket_mode not in cfg.OFFGRID_SOCKET_MODES:
            log_event(
                logging.WARNING,
                "runtime_device_state_invalid",
                device=dev.name,
                field="offgrid_socket_mode",
                value=desired_offgrid_socket_mode,
                runtime_source="runtime-state"
            )
            return

        # Zendure gridOffMode mapping:
        # off      -> gridOffMode=2
        # eco      -> gridOffMode=1
        # standard -> gridOffMode=0
        desired_grid_off_mode = cfg.OFFGRID_SOCKET_MODES[
            desired_offgrid_socket_mode
        ]
        self.warn_legacy_grid_off_mode(dev, desired_offgrid_socket_mode)
        if not self.state_field_known(
            dev, state, "gridOffMode", "grid_off_mode_reported"
        ):
            return
        current_grid_off_mode = int(state.grid_off_mode)
        fields = {
            "device": dev.name,
            "field": "gridOffMode",
            "current_value": current_grid_off_mode,
            "desired_mode": desired_offgrid_socket_mode,
            "desired_value": desired_grid_off_mode,
            "runtime_source": "runtime-state"
        }

        if current_grid_off_mode == desired_grid_off_mode:
            self.log_runtime_state_unchanged(fields)
            return

        if not self.device_state_writes_allowed(dev):
            fields.update(self.state_write_gate_fields(dev))

            log_event(
                logging.INFO,
                "dry_run_runtime_device_state_write",
                **fields
            )
            return

        try:
            ok = write_device_properties(
                dev,
                {"gridOffMode": desired_grid_off_mode},
                reason="runtime_device_state",
                field="gridOffMode",
                error_event="write_runtime_device_state_error",
                log_fields=fields
            )

            if not ok:
                return

            log_event(
                logging.INFO,
                "write_runtime_device_state",
                **fields
            )

        except Exception as e:
            log_event(
                logging.WARNING,
                "write_runtime_device_state_error",
                device=dev.name,
                field="gridOffMode",
                current_value=current_grid_off_mode,
                desired_value=desired_grid_off_mode,
                runtime_source="runtime-state",
                error=e
            )

    def apply_device_settings(self, dev, state):
        """Keep light, fan, buzzer and battery heating where the operator set them.

        Only a setting the operator set is written (``ems.zendure.device_settings``),
        behind the state gates and off is off, over the local API only. The
        settings are not control: a failure here is logged once and never
        ends the cycle that regulates the output.
        """

        stored = device_settings.stored_settings(self.runtime_state, dev.name)
        if not stored:
            self.device_settings.forget(dev.name)
            self.device_settings_failing.discard(dev.name)
            return
        if not self.state_reconciliation_supported(dev, "device_settings"):
            return

        try:
            self.device_settings.reconcile(
                dev,
                getattr(state, "setting_properties", None) or {},
                stored,
                allowed=self.device_state_writes_allowed(dev),
                gate_fields=lambda: self.state_write_gate_fields(dev),
                write=lambda properties, fields: write_device_properties(
                    dev,
                    properties,
                    reason="device_settings",
                    field=",".join(properties),
                    error_event="write_device_settings_error",
                    log_fields=fields,
                ),
            )
        except Exception as exc:
            if dev.name not in self.device_settings_failing:
                self.device_settings_failing.add(dev.name)
                logging.warning(
                    "event=device_settings_failed device=%s error=%s", dev.name, exc, exc_info=True
                )
            return
        self.device_settings_failing.discard(dev.name)

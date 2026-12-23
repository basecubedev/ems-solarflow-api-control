# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Control-loop device adapter backed by a Zendure MQTT broker.

Presents the same duck-typed interface the EMS control loop expects from a
``ZendureClient`` (metadata attributes, ``fetch()`` -> ``DeviceState``,
``write_output_limit()``) but reads telemetry from a shared per-broker
``ZendureMqttControlService`` snapshot cache and writes ``outputLimit`` by
publishing to the broker. It carries no HTTP session and does not participate in
HTTP state reconciliation (``supports_state_reconciliation = False``).
"""

import functools
import json
import logging
import math
import threading
import time
from collections import OrderedDict, deque

from ems import config as cfg
from ems.charge_record import (
    CHARGE_EXIT_FINAL,
    CHARGE_EXIT_PENDING,
    CHARGE_EXIT_TO_OUTPUT,
    ChargeRecord,
)
from ems.clients import DEVICE_STATE_PROPERTIES, parse_device
from ems.health import CommHealth
from ems.logging_utils import log_event
from ems.mqtt_control import dispatch
from ems.mqtt_control.command_state import (
    STATE_ACKNOWLEDGED,
    STATE_CONFIRMATION_TIMED_OUT,
    STATE_PUBLISHED,
    STATE_TIMED_OUT,
    CommandRecord,
    apply_confirmation_timeout,
    apply_reply,
    apply_timeout,
    complete_unconfirmed,
    confirm_from_expected_properties,
    confirm_from_telemetry,
    mark_publish_failed,
    mark_published,
    mark_superseded,
)
from ems.mqtt_control.confirmation import (
    DEFAULT_CONFIRMATION_TIMEOUT_SECONDS,
    resolve_confirmation_policy,
)
from ems.mqtt_control.zendure_commands import (
    PowerCommandError,
    build_power_command,
    next_power_message_id,
)
from ems.zendure.power_command import (
    ZenSdkOperationError,
    build_zensdk_power_operation,
)
from ems.power_direction import DEFAULT_SAFETY_PREEMPT_MARGIN_W, safety_reduction
from ems.mqtt_control.zendure_profiles import (
    OPERATION_CHARGE,
    OPERATION_DISCHARGE,
    OPERATION_IDLE,
    operation_for_target,
    WRITE_PROFILE_LEGACY_HUB,
    WRITE_PROFILE_LEGACY_OBJECT,
    hardware_profile_by_name,
)
from ems.device_contract import FAMILY_ZENDURE
from ems.zendure.capabilities import detect_capabilities
from ems.zendure_mqtt.config_entries import control_gate_for_broker_source
from ems.zendure_mqtt.service import SNAPSHOT_STALE
from ems.zendure_mqtt.snapshot import observable_metrics, pack_witness
from ems.zendure_mqtt.write_protocols import (
    CONTROL_PUBLISH_QOS,
    MqttPublishMessage,
    PROTOCOL_CUSTOM_PROPERTIES_WRITE,
    PROTOCOL_LEGACY_PROPERTIES_WRITE,
    build_output_limit_message,
    build_properties_write_message,
    canonical_profile_write_topic,
    resolve_write_protocol,
)

# Legacy hub/object hardware writes go through the function/invoke command
# builder; every other case keeps the properties/write path.
_INVOKE_WRITE_PROFILES = (WRITE_PROFILE_LEGACY_HUB, WRITE_PROFILE_LEGACY_OBJECT)

# Operations the automatic EMS controller emits: output (discharge), stop (idle)
# and, through the AC charge regulator while AC charging is on, charge.
_CONTROLLER_EMITTED_OPERATIONS = frozenset({OPERATION_DISCHARGE, OPERATION_IDLE, OPERATION_CHARGE})

# Safe default acknowledgement timeout: a published command with no correlated
# reply within this many seconds is timed out (never retried indefinitely).
DEFAULT_COMMAND_ACK_TIMEOUT_SECONDS = 10.0

# Five minutes spans many control cycles while keeping per-device evidence small.
DEFAULT_COMMAND_EVIDENCE_MAX_RECORDS = 64
DEFAULT_COMMAND_EVIDENCE_MAX_AGE_SECONDS = 300.0

MAX_COMMAND_ACK_TIMEOUT_SECONDS = 120.0
MAX_CONFIRMATION_TIMEOUT_SECONDS = 300.0
MAX_CONFIRMATION_TOLERANCE_W = 200
MAX_SAFETY_PREEMPT_MARGIN_W = 1000
MAX_COMMAND_EVIDENCE_RECORDS = 1024
MAX_COMMAND_EVIDENCE_AGE_SECONDS = 3600.0
UNCONFIRMED_OWN_TARGET_HISTORY = 2


class _WriteBlocked(Exception):
    """A power write cannot be built and must fail closed (no publish)."""

    def __init__(self, field, error):
        super().__init__(error)
        self.field = field
        self.error = error


def _validate_power_target(value):
    """Return an explicit integer watt target, or raise ``_WriteBlocked``.

    Only a real ``int`` (never ``bool``) is accepted — a numeric string, a float
    (fractional or not), a non-finite value, ``None`` or any object is a
    programming/tampering error, rejected with ``invalid_power_target`` and never
    coerced through ``int()``.
    """

    if isinstance(value, bool) or not isinstance(value, int):
        raise _WriteBlocked("outputLimit", "invalid_power_target")
    return value


def _bounded_tuning(value, default, low, high, cast=float):
    """``value`` cast and clamped to ``[low, high]``; ``default`` if unusable."""

    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return cast(min(high, max(low, number)))


def _reports_own_target(metrics, observed_output_limit, target, tolerance):
    """Whether a report shows ``target`` -- one of this client's own -- applied.

    A discharge or an idle shows as its ``outputLimit``. A charge does not: the
    device reports ``outputLimit`` 0 while it charges, never the negative
    target, so comparing the two read every steady charge of the EMS's own as a
    foreign writer. A charge shows as an ``outputLimit`` of 0 and, where the
    device reports one, an ``inputLimit`` at the charge power.
    """

    if isinstance(target, bool) or not isinstance(target, (int, float)):
        return False
    if target >= 0:
        return abs(float(observed_output_limit) - float(target)) <= tolerance
    if abs(float(observed_output_limit)) > tolerance:
        return False
    input_limit = metrics.get("inputLimit")
    if isinstance(input_limit, bool) or not isinstance(input_limit, (int, float)):
        return True
    return abs(float(input_limit) - abs(float(target))) <= tolerance


def _serialized(method):
    """Run ``method`` while holding the device client's command-state lock."""

    @functools.wraps(method)
    def locked(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    return locked


def _coerce_reply(payload):
    """Parse a reply payload (bytes/str/mapping) into a dict, or ``None``.

    A malformed reply from a hostile broker never raises; it is simply ignored.
    """

    if isinstance(payload, dict):
        return payload
    if isinstance(payload, (bytes, bytearray)):
        try:
            payload = payload.decode("utf-8")
        except (UnicodeDecodeError, AttributeError):
            return None
    if isinstance(payload, str):
        try:
            parsed = json.loads(payload)
        except (ValueError, TypeError):
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


class ZendureMqttDeviceClient:
    """A Zendure inverter controlled over MQTT rather than the local HTTP API.

    ``charge_commanded`` says whether the EMS's own charge is on the device: from
    a charge this client published until a fresh report shows the device left
    it after an exit (see :class:`ChargeRecord`). A queued target has not been
    published and changes nothing, and neither does the broker accepting the
    exit. The controller reads it as its own record of a charge, the one that
    outlives a reset of its regulation memory or the device's absence.

    Three threads call one instance: the control loop (dispatch, describe), the
    fetch executor (``fetch``) and the MQTT network thread (``handle_reply``,
    which may publish the queued target). Every public method that reads or
    changes the command state holds one reentrant per-device lock, so those
    calls run one at a time. The lock is held across the broker publish: paho
    only queues the packet there, and the network thread holds none of the
    locks a publish takes while it delivers a reply. It does not cover
    ``read_health``/``write_health`` read directly by other code, the dispatch
    observer's own state, or the order in which the broker delivers.
    """

    ip = "mqtt"
    supports_state_reconciliation = False
    family = FAMILY_ZENDURE
    observed_product = None
    # ``_enforce_power_limit`` refuses a charge above ``max_power``; the
    # regulator reads this so it never allocates a charge the transport drops.
    charge_bounded_by_max_power = True

    def __init__(
        self,
        name,
        service,
        *,
        device_id,
        topic_family,
        source,
        broker_ref=None,
        product_key=None,
        write_topic=None,
        write_protocol=None,
        hardware_profile=None,
        power_write_profile=None,
        serial_number=None,
        min_soc=0,
        max_soc=0,
        ac_discharge_enabled=True,
        ac_charge_enabled=True,
        max_charge_power_w=0,
        smart_mode=1,
        grid_off_mode=None,
        max_power=None,
        pv_kwp=1.0,
        battery_kwh=1.0,
        pv_priority_factor=1.0,
        command_ack_timeout_seconds=DEFAULT_COMMAND_ACK_TIMEOUT_SECONDS,
        confirmation_timeout_seconds=DEFAULT_CONFIRMATION_TIMEOUT_SECONDS,
        confirmation_tolerance_w=None,
        safety_preempt_margin_w=DEFAULT_SAFETY_PREEMPT_MARGIN_W,
        telemetry_confirmation_supported=None,
        command_evidence_max_records=DEFAULT_COMMAND_EVIDENCE_MAX_RECORDS,
        command_evidence_max_age_seconds=DEFAULT_COMMAND_EVIDENCE_MAX_AGE_SECONDS,
    ):
        self._lock = threading.RLock()
        self.name = name
        self._service = service
        self._device_id = device_id
        self._topic_family = topic_family
        self._product_key = product_key
        self._write_topic = write_topic
        self.source = source
        self.broker_ref = broker_ref
        self.write_protocol = resolve_write_protocol(topic_family, write_protocol)
        # A pinned hardware profile (from config) selects the write adapter, never
        # the topic family. Absent a profile, the legacy properties/write path is
        # used unchanged.
        self.hardware_profile = hardware_profile
        self._power_profile = (
            hardware_profile_by_name(hardware_profile) if hardware_profile else None
        )
        # An explicitly configured hardware profile that does not resolve to a
        # known model must never fall back to a topic-family write path: the
        # device fails closed rather than publishing an unverified command. A
        # stored power_write_profile that contradicts the resolved model is the
        # same class of tampered/corrupt config and also fails closed, even if
        # config validation was bypassed.
        self._hardware_profile_invalid = (
            bool(hardware_profile) and self._power_profile is None
        ) or (
            self._power_profile is not None
            and isinstance(power_write_profile, str)
            and power_write_profile.strip()
            and power_write_profile.strip() != self._power_profile.power_write_profile
        )
        # Command lifecycle. ``_active_command`` is the single in-flight command
        # (queued/published/acknowledged) awaiting a terminal outcome. Exactly one
        # command is in flight per physical device: a changed target while one is
        # active is stored in ``_pending_target`` (a single slot, never a queue)
        # and published once the active command reaches a terminal state.
        # ``_last_command`` is the most recent record for diagnostics.
        self._active_command = None
        self._pending_target = None
        self._pending_correlation_id = None
        self._active_correlation_id = None
        self._last_command = None
        self._last_command_state = None
        self._command_evidence = OrderedDict()
        self._command_evidence_max_records = _bounded_tuning(
            command_evidence_max_records,
            DEFAULT_COMMAND_EVIDENCE_MAX_RECORDS,
            1,
            MAX_COMMAND_EVIDENCE_RECORDS,
            int,
        )
        self._command_evidence_max_age_s = _bounded_tuning(
            command_evidence_max_age_seconds,
            DEFAULT_COMMAND_EVIDENCE_MAX_AGE_SECONDS,
            0.0,
            MAX_COMMAND_EVIDENCE_AGE_SECONDS,
        )
        self._dispatch_observer = None
        self._dispatch_sequence = 0
        self._command_ack_timeout_s = _bounded_tuning(
            command_ack_timeout_seconds,
            DEFAULT_COMMAND_ACK_TIMEOUT_SECONDS,
            0.0,
            MAX_COMMAND_ACK_TIMEOUT_SECONDS,
        )
        self._confirmation_timeout_s = _bounded_tuning(
            confirmation_timeout_seconds,
            DEFAULT_CONFIRMATION_TIMEOUT_SECONDS,
            0.0,
            MAX_CONFIRMATION_TIMEOUT_SECONDS,
        )
        # None -> use the profile's default confirmation tolerance.
        self._confirmation_tolerance_w = (
            None
            if confirmation_tolerance_w is None
            else _bounded_tuning(
                confirmation_tolerance_w, None, 0, MAX_CONFIRMATION_TOLERANCE_W, int
            )
        )
        self._safety_preempt_margin_w = _bounded_tuning(
            safety_preempt_margin_w,
            DEFAULT_SAFETY_PREEMPT_MARGIN_W,
            0,
            MAX_SAFETY_PREEMPT_MARGIN_W,
            int,
        )
        # None -> resolve from the write profile; explicit False -> no reliable
        # telemetry confirmation (completed_unconfirmed after publish/ack).
        self._telemetry_confirmation_override = telemetry_confirmation_supported
        self._last_confirmed_target = None
        self._last_confirmed_monotonic = None
        self._unconfirmed_own_targets = deque(maxlen=UNCONFIRMED_OWN_TARGET_HISTORY)
        self._ignored_report_values = []
        self._ignored_report_values_named = set()
        self._foreign_streak = 0
        self._foreign_last_observed_monotonic = None
        self._external_control_suspected = None
        self._charge = ChargeRecord(resend_after_s=self._confirmation_timeout_s)
        self.sn = serial_number or device_id
        # The trusted physical serial when one is configured, else None. ``sn``
        # falls back to the route/device id for a serial-less device, so it is not
        # a trustworthy cross-transport identity; ``physical_serial`` distinguishes
        # a real, bindable serial from that fallback.
        self.physical_serial = serial_number or None
        self.control_gate = control_gate_for_broker_source(source)
        self.min_soc = cfg.device_soc_limit(name, "min_soc", min_soc)
        self.max_soc = cfg.device_soc_limit(name, "max_soc", max_soc)
        self.ac_discharge_enabled = bool(ac_discharge_enabled)
        self.ac_charge_enabled = bool(ac_charge_enabled)
        self.max_charge_power_w = max_charge_power_w or 0
        self.smart_mode = smart_mode
        self.grid_off_mode = grid_off_mode
        self.max_power = cfg.device_power_ceiling(max_power)
        self.pv_kwp = pv_kwp or 1.0
        self.battery_kwh = battery_kwh or 1.0
        self.pv_priority_factor = pv_priority_factor or 1.0
        self.read_health = CommHealth(name, kind="read")
        self.write_health = CommHealth(name, kind="write")

    @property
    @_serialized
    def charge_commanded(self):
        return self._charge.open

    @_serialized
    def charge_exit_due(self):
        return self._charge.exit_due(time.monotonic())

    @_serialized
    def charge_exit_exhausted(self):
        """Whether the exit is spent on a charge only grid draw shows, and none of it is in flight."""

        active = self._active_command
        if active is not None and active.is_active:
            return False
        return self._charge.exit_exhausted(time.monotonic())

    @_serialized
    def found_exit_due(self):
        """Whether the one exit to AC input found after a start may go out now.

        Not while a command is in flight: every command here carries the
        direction, so that command is the exit still on its way.
        """

        active = self._active_command
        if active is not None and active.is_active:
            return False
        return self._charge.found_exit_due(time.monotonic())

    @_serialized
    def found_exit_exhausted(self):
        """Whether that exit is spent, and no command of it is still in flight."""

        active = self._active_command
        if active is not None and active.is_active:
            return False
        return self._charge.found_exit_exhausted(time.monotonic())

    @property
    @_serialized
    def found_exit_attempts(self):
        return self._charge.found_exit_attempts

    @property
    @_serialized
    def found_charge_left(self):
        return self._charge.found_charge_left

    @_serialized
    def release_charge_record(self):
        """The charge is not the EMS's from here: a claim that writes its own, or the device's."""

        self._charge.release()

    @_serialized
    def fetch(self):
        """Map a fresh broker snapshot to a DeviceState, else signal read failure.

        Reject stale telemetry so the controller cannot act on a device whose
        broker disconnected or stopped publishing: a stale or unseen snapshot is
        reported as an unavailable read (``None``), never silently reused. A fresh
        snapshot may also confirm an acknowledged command from real telemetry.
        """

        start = time.monotonic()
        now = time.monotonic()
        # Freshness uses the service's own clock (test-injectable); command timing
        # uses this client's monotonic clock — never conflate the two.
        status = self._service.snapshot_status(self._device_id)
        state = None
        if status.is_fresh:
            metrics = status.snapshot.metrics or {}
            observable = observable_metrics(metrics)
            self._note_ignored_report_values(
                sorted(
                    key
                    for key in DEVICE_STATE_PROPERTIES
                    if key in metrics and key not in observable
                )
            )
            state = parse_device({
                "properties": observable,
                # The aggregator holds the pack list separately; without it a
                # spurious ``packNum: 0`` would latch in the merged metrics.
                "packData": pack_witness(status.snapshot),
            })
            # Attempt telemetry confirmation from this fresh snapshot BEFORE
            # settling timeouts, so confirming telemetry in the same fetch wins
            # over a confirmation deadline that has just elapsed.
            self._confirm_from_snapshot(state, status.snapshot, now)
            self._detect_external_control(status.snapshot)
            self._charge.observe(state, setpoint_reported="inputLimit" in observable)
        else:
            record = self._active_command
            policy = self._confirmation_policy()
            if (
                record is not None
                and not record.confirmed
                and policy.telemetry_confirmation_supported
                and policy.confirmation_metric
            ):
                record.confirmation_block_reason = (
                    f"{policy.confirmation_metric}: no_fresh_snapshot"
                )
        # Settle the in-flight command's deadline and flush any pending target.
        self._expire_active_command(now)
        if not status.is_fresh:
            self.read_health.record_failure(
                error="mqtt_snapshot_stale" if status.state == SNAPSHOT_STALE else "no_snapshot",
                latency_ms=(time.monotonic() - start) * 1000.0,
            )
            return None
        self.read_health.record_success((time.monotonic() - start) * 1000.0)
        return state

    def capabilities(self, state):
        """What the device can do this cycle, read from its firmware's report (ems.device_contract)."""

        return detect_capabilities(state)

    def resolved_hardware_profile(self):
        """The model the device is: the profile its config entry pins (ems.device_contract)."""

        return self.hardware_profile

    def write_output_limit(self, value):
        """Publish a power write; return whether the request was accepted (bool).

        Backward-compatible wrapper over :meth:`dispatch_output_limit`. The
        structured result the controller consumes distinguishes a *published*
        target from one merely *coalesced* or *queued* behind an in-flight
        command; this wrapper collapses that to the historic boolean.
        """

        return bool(self.dispatch_output_limit(value))

    @_serialized
    def set_dispatch_observer(self, observer):
        """Observe later outcomes for targets initially returned as queued."""

        self._dispatch_observer = observer if callable(observer) else None

    def _next_dispatch_correlation_id(self):
        self._dispatch_sequence += 1
        return f"dispatch-{self._dispatch_sequence}"

    def _notify_dispatch_observer(self, result):
        observer = self._dispatch_observer
        if observer is None:
            return
        try:
            observer(result)
        except Exception:
            # Audit delivery must never disturb the command lifecycle.
            return

    def _discard_pending_target(self, reason):
        target = self._pending_target
        correlation_id = self._pending_correlation_id
        self._pending_target = None
        self._pending_correlation_id = None
        if target is not None:
            self._notify_dispatch_observer(
                dispatch.superseded(
                    target, correlation_id=correlation_id, reason=reason
                )
            )

    @_serialized
    def cancel_pending_output_limit(self, reason):
        """Drop a target queued behind the in-flight command.

        A queued target is the controller's intent for the cycle that asked
        for it. Once the controller skips this device, flushing it later would
        command power that no current decision asked for.
        """

        self._discard_pending_target(reason)

    @_serialized
    def dispatch_output_limit(self, value, charge_exit=None):
        """Publish a power write and report the structured dispatch outcome.

        Every ZenSDK power command already carries its modes and an invoke
        command is one operation, so ``charge_exit`` names no shape here.
        ``CHARGE_EXIT_FINAL``, the shutdown release, is published whatever
        command is in flight and whatever the resend window says, because it is
        the last command this process writes. ``CHARGE_EXIT_TO_OUTPUT``, the
        one exit to AC input found after a start, keeps its own resend window
        and counts its attempts, ``FOUND_EXIT_ATTEMPTS`` at most, as the local
        API does.

        Every attempted write builds one :class:`CommandRecord` (queued ->
        published/rejected) — a broker publish is transport-level only, never
        acceptance. Routing is decided by the pinned hardware profile: legacy
        hub/object models build a ``function/invoke`` deviceAutomation command, a
        ZenSDK profile keeps the ``properties/write`` shape, a telemetry-only
        profile never writes. Exactly one command is in flight per physical
        device: a repeat of the in-flight target is coalesced (no republish); a
        changed non-safety target is queued as the single latest pending target; a
        safety reduction preempts the in-flight command and publishes immediately.
        With no command in flight, a non-negative target other than the
        shutdown release is held back while an exit from the EMS's own charge
        is out and its resend window open, and, once ``FOUND_EXIT_ATTEMPTS``
        exits went to a charge only grid draw shows, until that charge is left
        to the device; the one exit to AC input found after a start is held
        while its own window is open or its attempts are spent. A changed
        target replacing an exit still in flight is not held: every command
        here carries the direction, so it is an exit itself. Once those exits
        are spent it is, so a moving load sends no further exit -- except the
        shutdown release and a target that preempts the command in flight: a
        stop to 0 W, a cut by the safety margin, a new charge. With no command
        in flight, a stop or such a cut below the target the last exit carried
        is not held either (K23). A reduction let through either hold is the
        device's target, not an exit: it keeps the last exit's resend window
        and count, so the charge is left to the device when it would have been.
        The controller and its write gates are unchanged.
        """

        now = time.monotonic()
        # Settle the in-flight command's deadline first, but do not auto-flush a
        # stale pending target here — a fresh target supersedes any pending one.
        self._expire_active_command(now)
        try:
            target = _validate_power_target(value)
        except _WriteBlocked as blocked:
            self.write_health.record_failure(
                error=blocked.error, latency_ms=0.0, field=blocked.field
            )
            return dispatch.rejected(None, reason=blocked.error)
        try:
            # Reject an unsupported/over-limit target up front so it is never
            # stored as a pending target behind an in-flight command.
            self._precheck_target(target)
        except _WriteBlocked as blocked:
            self.write_health.record_failure(
                error=blocked.error, latency_ms=0.0, field=blocked.field
            )
            return dispatch.rejected(target, reason=blocked.error)
        final = charge_exit == CHARGE_EXIT_FINAL
        found_exit = charge_exit == CHARGE_EXIT_TO_OUTPUT
        active = self._active_command
        if active is not None and active.is_active:
            held = (
                not final
                and self._charge.open
                and self._charge.drawn_exits_spent()
            )
            if held and not self._should_preempt(active.target_w, target):
                self._discard_pending_target("superseded_by_pending_charge_exit")
                return dispatch.coalesced(target, command_state=CHARGE_EXIT_PENDING)
            if active.target_w == target and not final:
                # The in-flight target is already committed; drop any stale pending.
                self._discard_pending_target("superseded_by_active_target")
                return dispatch.coalesced(
                    target,
                    message_id=active.message_id,
                    command_state=active.state,
                    correlation_id=self._active_correlation_id,
                )
            if final or self._should_preempt(active.target_w, target):
                # Safety preemption: retire the in-flight command out of the slot
                # and publish the safer target now, never waiting behind it. The
                # retired command is terminal, so its late reply/telemetry can
                # never confirm the replacement.
                mark_superseded(active, now_monotonic=now)
                self._release_superseded(active)
                self._discard_pending_target("superseded_by_safety_target")
                return self._publish_target(
                    target, now, found_exit=found_exit, reduction=held and target >= 0
                )
            if self._should_supersede_latest(active):
                mark_superseded(active, now_monotonic=now)
                self._release_superseded(active)
                self._discard_pending_target("superseded_by_latest_target")
                return self._publish_target(target, now, found_exit=found_exit)
            if self._pending_target == target and self._pending_correlation_id:
                correlation_id = self._pending_correlation_id
            else:
                self._discard_pending_target("superseded_by_new_target")
                correlation_id = self._next_dispatch_correlation_id()
            self._pending_target = target
            self._pending_correlation_id = correlation_id
            return dispatch.queued(
                target,
                command_state=active.state,
                correlation_id=correlation_id,
            )

        held = target >= 0 and not final and self._exit_held(now, found_exit)
        if held and not self._reduces_held_exit(target):
            self._discard_pending_target("superseded_by_pending_charge_exit")
            return dispatch.coalesced(target, command_state=CHARGE_EXIT_PENDING)

        # No command in flight: the fresh target is the latest intent and takes the
        # slot immediately. A pending target it repeats is published under the
        # correlation it was queued with; any other pending target is superseded.
        if self._pending_target == target and self._pending_correlation_id:
            correlation_id = self._pending_correlation_id
            self._pending_target = None
            self._pending_correlation_id = None
            return self._publish_target(
                target,
                now,
                correlation_id=correlation_id,
                found_exit=found_exit,
                reduction=held,
            )
        self._discard_pending_target("superseded_by_fresh_target")
        return self._publish_target(target, now, found_exit=found_exit, reduction=held)

    def _exit_held(self, now, found_exit):
        """Whether an exit is out and its resend window still open."""

        if self._charge.open:
            return not self._charge.exit_due(now)
        return found_exit and not self._charge.found_exit_due(now)

    @_serialized
    def write_properties(
        self, properties, *, reason, field=None, error_event=None, log_fields=None
    ):
        """Transport-neutral property-write capability, MQTT implementation.

        Publishes a validated property set to this device's own
        ``properties/write`` topic. Only a resolved ZenSDK profile carries a
        verified MQTT property-write contract, and only its model-declared
        property names with safe integer values are accepted; anything else is
        rejected without a publish. Write gates are enforced by the caller —
        exactly the contract :meth:`dispatch_output_limit` follows. State
        writes are not power commands: they bypass the single-in-flight power
        command slot (``error_event``/``log_fields`` exist for HTTP-signature
        parity and are unused here).
        """

        try:
            message, message_id = self._prepare_property_write(properties)
        except _WriteBlocked as blocked:
            self.write_health.record_failure(
                error=blocked.error, latency_ms=0.0, field=blocked.field
            )
            return dispatch.rejected(None, reason=blocked.error)
        start = time.monotonic()
        ok = self._publish_message(message).accepted
        latency_ms = (time.monotonic() - start) * 1000.0
        health_field = field or ",".join(properties)
        if ok:
            self.write_health.record_success(latency_ms, field=health_field)
            return dispatch.published(None, message_id=message_id)
        self.write_health.record_failure(
            error="publish_failed", latency_ms=latency_ms, field=health_field
        )
        return dispatch.failed(None, message_id=message_id, reason="publish_failed")

    _PROPERTY_VALUE_RANGES = {
        "acMode": (1, 2),
        "smartMode": (0, 1),
        "outputLimit": (0, None),
        "inputLimit": (0, None),
    }

    def _prepare_property_write(self, properties):
        """Validate a property set and build its publish, or raise ``_WriteBlocked``."""

        if self._hardware_profile_invalid:
            raise _WriteBlocked("properties", "unknown_hardware_profile")
        profile = self._power_profile
        if profile is None or not profile.state_property_writes:
            raise _WriteBlocked("properties", "property_write_unsupported")
        if not isinstance(properties, dict) or not properties:
            raise _WriteBlocked("properties", "invalid_property_value")
        for key, value in properties.items():
            if key not in profile.state_property_writes:
                raise _WriteBlocked(key, "property_write_unsupported")
            if isinstance(value, bool) or not isinstance(value, int):
                raise _WriteBlocked(key, "invalid_property_value")
            minimum, maximum = self._PROPERTY_VALUE_RANGES.get(key, (None, None))
            if minimum is not None and value < minimum:
                raise _WriteBlocked(key, "invalid_property_value")
            if maximum is not None and value > maximum:
                raise _WriteBlocked(key, "invalid_property_value")
            if key in ("outputLimit", "inputLimit"):
                max_power = self.max_power
                if (
                    isinstance(max_power, (int, float))
                    and max_power > 0
                    and value > max_power
                ):
                    raise _WriteBlocked(key, "target_above_maximum")

        message_id = next_power_message_id()
        message = build_properties_write_message(
            PROTOCOL_LEGACY_PROPERTIES_WRITE,
            properties=properties,
            topic_family=self._topic_family,
            product_key=self._product_key,
            device_id=self._device_id,
            write_topic=None,
            message_id=message_id,
            qos=CONTROL_PUBLISH_QOS,
        )
        if message is None:
            raise _WriteBlocked("properties", "no_write_protocol")
        return message, message_id

    def check_property_writes(self, properties):
        """Return ``{key: reason}`` for property values this device cannot write.

        Read-only preflight mirroring :meth:`_prepare_property_write`'s validation
        without publishing, so a caller (e.g. the hardware probe) can prove the
        complete captured state is restorable before the first write. An empty
        result means every property is writable/restorable.
        """

        if not isinstance(properties, dict):
            return {}
        if self._hardware_profile_invalid:
            return {key: "unknown_hardware_profile" for key in properties}
        profile = self._power_profile
        if profile is None or not profile.state_property_writes:
            return {key: "property_write_unsupported" for key in properties}
        writable = set(profile.state_property_writes)
        reasons = {}
        for key, value in properties.items():
            if key not in writable:
                reasons[key] = "property_write_unsupported"
                continue
            if isinstance(value, bool) or not isinstance(value, int):
                reasons[key] = "invalid_property_value"
                continue
            minimum, maximum = self._PROPERTY_VALUE_RANGES.get(key, (None, None))
            if minimum is not None and value < minimum:
                reasons[key] = "invalid_property_value"
                continue
            if maximum is not None and value > maximum:
                reasons[key] = "invalid_property_value"
                continue
            if key in ("outputLimit", "inputLimit"):
                max_power = self.max_power
                if (
                    isinstance(max_power, (int, float))
                    and max_power > 0
                    and value > max_power
                ):
                    reasons[key] = "target_above_maximum"
        return reasons

    def _should_supersede_latest(self, active):
        """Whether a changed target replaces the in-flight command immediately.

        Only for a still-``published`` command on a no-ack profile: it has no
        acknowledgement coming and can settle only via slow telemetry, so the
        newest target is the honest intent. Ack-capable profiles keep their
        short queue-behind-ack discipline.
        """

        return (
            active.state == STATE_PUBLISHED
            and not self._reply_contract().supports_acknowledgement
        )

    def _should_preempt(self, active_target, new_target):
        """Whether a changed target must preempt the in-flight command for safety.

        :func:`~ems.power_direction.safety_reduction`: a full stop (0 W), a
        change of direction into or out of a charge -- which on an ack profile
        held the device drawing until the charge command timed out -- or a
        reduction of discharge output by at least the safety margin. Anything
        else waits as the pending target instead (no broker spam). The
        reduction must also strictly exceed the confirmation tolerance, so a
        preempting command can never be cross-confirmed by stale telemetry still
        reporting the old (superseded) target within tolerance — this holds even
        if the margin is misconfigured below the tolerance.
        """

        return safety_reduction(
            active_target,
            new_target,
            margin_w=self._safety_preempt_margin_w,
            tolerance_w=self._confirmation_policy().confirmation_tolerance_w,
        )

    def _reduces_held_exit(self, target):
        """Whether ``target`` preempts the target the held exit left on the device."""

        return self._charge.reduces_exit(
            target,
            margin_w=self._safety_preempt_margin_w,
            tolerance_w=self._confirmation_policy().confirmation_tolerance_w,
        )

    def _publish_target(
        self, target, now, *, correlation_id=None, found_exit=False, reduction=False
    ):
        """Build and publish one correlated command; return a dispatch result.

        ``reduction`` is a safety reduction let through an exit's hold, which
        the charge record takes as the device's target and not as an exit.
        """

        correlation_id = correlation_id or self._next_dispatch_correlation_id()

        try:
            message, message_id, operation, expected = self._build_write(target)
        except _WriteBlocked as blocked:
            self.write_health.record_failure(
                error=blocked.error, latency_ms=0.0, field=blocked.field
            )
            return dispatch.rejected(
                target, reason=blocked.error, correlation_id=correlation_id
            )

        record = CommandRecord(
            message_id=message_id,
            device_id=self._device_id,
            operation=operation,
            target_w=target,
            created_monotonic=now,
            device_key=self._device_id,
            topic=message.topic,
            correlation_id=correlation_id,
            expected_properties=expected,
        )
        start = time.monotonic()
        submission = self._publish_message(message)
        publish_completed = time.monotonic()
        ok = submission.accepted
        latency_ms = (publish_completed - start) * 1000.0
        field = "power_command" if operation is not None and record.topic and record.topic.endswith("function/invoke") else "outputLimit"
        if ok:
            # Confirmation provenance starts only once the local transport has
            # actually accepted the publish. Telemetry observed while building or
            # submitting the command is conservatively pre-command evidence.
            mark_published(record, now_monotonic=publish_completed)
            record.publish_mid = submission.mid
            record.publish_delivery_token = submission.delivery_token
            record.broker_delivery = (
                "pending" if submission.mid is not None else "untracked"
            )
            policy = self._confirmation_policy()
            if (
                policy.telemetry_confirmation_supported
                and policy.confirmation_metric
            ):
                record.confirmation_block_reason = (
                    f"{policy.confirmation_metric}: no_fresh_snapshot"
                )
            self.write_health.record_success(latency_ms, field=field)
            # A profile with neither a verified acknowledgement nor reliable
            # telemetry confirmation cannot be device-confirmed at all: a
            # successful publish is the strongest honest signal, so complete now
            # instead of occupying the slot until a meaningless timeout.
            if not self._reply_contract().supports_acknowledgement and not (
                self._confirmation_policy().telemetry_confirmation_supported
            ):
                complete_unconfirmed(record, now_monotonic=publish_completed)
        else:
            mark_publish_failed(record)
            self.write_health.record_failure(
                error="publish_failed", latency_ms=latency_ms, field=field
            )
        self._active_command = record if record.is_active else None
        self._active_correlation_id = correlation_id if record.is_active else None
        self._last_command = record
        self._last_command_state = record.state
        if ok:
            if target < 0:
                self._charge.charge_sent(abs(target))
            elif reduction:
                self._charge.reduction_sent(target)
            else:
                self._charge.exit_sent(publish_completed, target)
                if found_exit:
                    self._charge.found_exit_sent(publish_completed)
            self._remember_command_evidence(record, publish_completed)
            return dispatch.published(
                target,
                message_id=record.message_id,
                command_state=record.state,
                correlation_id=correlation_id,
            )
        return dispatch.failed(
            target,
            message_id=record.message_id,
            correlation_id=correlation_id,
        )

    def _publish_message(self, message):
        """Publish via the service with QoS/retain metadata intact.

        Falls back to the legacy ``(topic, payload)`` service API — kept for
        older service doubles — which can carry no metadata and no delivery
        mid, so broker delivery stays untracked there.
        """

        from ems.zendure_mqtt.control import PublishSubmission

        publish = getattr(self._service, "publish_message", None)
        if callable(publish):
            result = publish(message)
            if isinstance(result, PublishSubmission):
                return result
            return PublishSubmission(bool(result))
        ok = self._service.publish_output_limit(message.topic, message.payload)
        return PublishSubmission(bool(ok))

    def _settle_broker_delivery(self, record, now_monotonic):
        """Observe PUBACK-based delivery for the in-flight command's publish.

        Purely observational and bounded: a delivery timeout never terminates
        the command (the confirmation lifecycle governs that); it only records
        that the broker never acknowledged the publish within the window.
        """

        if record is None or record.broker_delivery != "pending":
            return
        delivery_reference = record.publish_delivery_token or record.publish_mid
        delivery_status = getattr(self._service, "delivery_status", None)
        status = delivery_status(delivery_reference) if callable(delivery_status) else None
        confirmed = getattr(self._service, "delivery_confirmed", None)
        if status == "delivered" or (
            status is None and callable(confirmed) and confirmed(delivery_reference)
        ):
            record.broker_delivery = "delivered"
            record.delivered_monotonic = now_monotonic
            return
        if status == "disconnected" or (
            status is None and getattr(self._service, "connected", None) is False
        ):
            record.broker_delivery = "disconnected"
            return
        if (
            record.published_monotonic is not None
            and (now_monotonic - record.published_monotonic)
            >= self._command_ack_timeout_s
        ):
            record.broker_delivery = "timeout"

    def _command_evidence_key(self, record):
        token = record.publish_delivery_token
        if token is not None:
            return ("submission", token)
        return (
            "legacy",
            record.publish_mid,
            record.message_id,
            record.created_monotonic,
        )

    def _remember_command_evidence(self, record, now_monotonic):
        self._command_evidence[self._command_evidence_key(record)] = record
        self._prune_command_evidence(now_monotonic)

    def _prune_command_evidence(self, now_monotonic):
        for key, record in tuple(self._command_evidence.items()):
            if record is self._active_command:
                continue
            origin = (
                record.published_monotonic
                if record.published_monotonic is not None
                else record.created_monotonic
            )
            if (now_monotonic - origin) > self._command_evidence_max_age_s:
                self._command_evidence.pop(key, None)
        while len(self._command_evidence) > self._command_evidence_max_records:
            removable = next(
                (
                    key
                    for key, record in self._command_evidence.items()
                    if record is not self._active_command
                ),
                None,
            )
            if removable is None:
                break
            self._command_evidence.pop(removable, None)

    def _reconcile_terminal_delivery(self, now_monotonic):
        """Settle delivery for every retained command, including older terminals."""

        for record in tuple(self._command_evidence.values()):
            if record is self._active_command or not record.is_terminal:
                continue
            self._settle_broker_delivery(record, now_monotonic)
        self._prune_command_evidence(now_monotonic)

    def _flush_pending_target(self, now):
        """Publish the single pending target once the active slot is free."""

        if self._active_command is not None:
            return
        target = self._pending_target
        if target is None:
            return
        correlation_id = self._pending_correlation_id
        self._pending_target = None
        self._pending_correlation_id = None
        result = self._publish_target(target, now, correlation_id=correlation_id)
        self._notify_dispatch_observer(result)
        return result

    def _precheck_target(self, target_w):
        """Validate that ``target_w`` could be published now; raise if not.

        Runs every capability/limit guard WITHOUT allocating a message id or
        building a payload, so an unsupported, over-limit or non-addressable
        changed target is rejected immediately and never stored as a pending
        target. Returns the resolved operation. The requested operation is the
        sign of the target.
        """

        if self._hardware_profile_invalid:
            raise _WriteBlocked("outputLimit", "unknown_hardware_profile")
        operation = operation_for_target(target_w)
        if self._power_profile is not None:
            self._require_supported_operation(operation)
            self._enforce_power_limit(target_w, operation)
            return operation
        # No pinned profile: only the explicit custom escape hatch authorizes, and
        # a properties/write must never carry a negative outputLimit.
        if operation == OPERATION_CHARGE:
            raise _WriteBlocked("outputLimit", "charge_target_unsupported")
        self._enforce_power_limit(target_w, operation)
        if self.write_protocol is None:
            raise _WriteBlocked("outputLimit", "no_write_protocol")
        # The custom escape hatch requires an explicit, valid publish topic (never
        # an MQTT subscription filter). Fail closed on an invalid topic.
        from ems.zendure_mqtt.write_protocols import publish_topic_error

        if publish_topic_error(self._write_topic) is not None:
            raise _WriteBlocked("outputLimit", "invalid_write_topic")
        return operation

    def _build_write(self, target_w):
        """Return ``(topic, payload, message_id, operation, expected_properties)``
        or raise ``_WriteBlocked``.

        The single place that turns a signed target into an addressed, model-aware
        publish. It never publishes and never falls back to an unverified shape.
        Validation runs first (:meth:`_precheck_target`), so a message id is
        allocated only for a supported, in-range target.
        """

        self._precheck_target(target_w)

        profile = self._power_profile
        if profile is not None:
            write_profile = profile.power_write_profile
            if write_profile in _INVOKE_WRITE_PROFILES:
                message_id = next_power_message_id()
                try:
                    command = build_power_command(
                        hardware_profile=self.hardware_profile,
                        target_w=target_w,
                        product_key=self._product_key,
                        device_id=self._device_id,
                        message_id=message_id,
                        timestamp=int(time.time()),
                    )
                except PowerCommandError as exc:
                    raise _WriteBlocked(
                        "power_command", "unsupported_power_operation"
                    ) from exc
                payload = json.dumps(command.payload).encode("utf-8")
                message = MqttPublishMessage(
                    topic=command.topic,
                    payload=payload,
                    qos=CONTROL_PUBLISH_QOS,
                    retain=False,
                )
                return (
                    message,
                    message_id,
                    command.operation,
                    command.expected_properties,
                )
            # ZenSDK: atomic mode+power contract; a bare outputLimit is ignored
            # by a device in an inactive mode.
            try:
                contract = build_zensdk_power_operation(target_w)
            except ZenSdkOperationError as exc:
                raise _WriteBlocked(
                    "outputLimit", "unsupported_power_operation"
                ) from exc
            message_id = next_power_message_id()
            message = build_properties_write_message(
                PROTOCOL_LEGACY_PROPERTIES_WRITE,
                properties=contract.properties,
                topic_family=self._topic_family,
                product_key=self._product_key,
                device_id=self._device_id,
                write_topic=None,
                message_id=message_id,
                qos=CONTROL_PUBLISH_QOS,
            )
            if message is None:
                raise _WriteBlocked("outputLimit", "no_write_protocol")
            return message, message_id, contract.operation, contract.expected_properties

        return self._build_properties_write(target_w, self.write_protocol)

    def _require_supported_operation(self, operation):
        """Reject an operation the pinned model does not support (no publish)."""

        from ems.mqtt_control.power_capability import (
            BLOCK_BROKER_SOURCE_UNKNOWN,
            BLOCK_BROKER_SOURCE_WRITE_UNVERIFIED,
            BLOCK_OPERATION_UNSUPPORTED,
            BLOCK_TRANSPORT_WRITE_NOT_IMPLEMENTED,
            resolve_power_write_capability,
        )

        cap = resolve_power_write_capability(
            topic_family=self._topic_family,
            hardware_profile=self.hardware_profile,
            broker_source=self.source,
            operation=operation,
        )
        if cap.supported:
            return
        if cap.block_reason == BLOCK_OPERATION_UNSUPPORTED:
            error = (
                "charge_target_unsupported"
                if operation == OPERATION_CHARGE
                else "unsupported_power_operation"
            )
        elif cap.block_reason in (
            BLOCK_TRANSPORT_WRITE_NOT_IMPLEMENTED,
            BLOCK_BROKER_SOURCE_UNKNOWN,
            BLOCK_BROKER_SOURCE_WRITE_UNVERIFIED,
        ):
            error = cap.block_reason
        else:
            # Deferred/unknown writable profile → telemetry only.
            error = "telemetry_only_hardware"
        raise _WriteBlocked("outputLimit", error)

    def _enforce_power_limit(self, target_w, operation):
        """Bound a target to the configured safe maximum (defense in depth).

        No model-specific physical limit is invented: until exact per-model limits
        are verified the configured ``max_power`` is the required, enforced ceiling
        for both discharge and charge magnitude.
        """

        if operation == OPERATION_IDLE:
            return
        max_power = self.max_power
        if not isinstance(max_power, (int, float)) or max_power <= 0:
            # No configured safe maximum resolved (config not loaded); the model
            # capability and strict validation above remain the backstop. In a
            # running EMS ``max_power`` falls back to the loaded max_device_power.
            return
        if abs(target_w) > max_power:
            raise _WriteBlocked("outputLimit", "target_above_maximum")

    def _build_properties_write(self, target_w, protocol):
        """Single-property outputLimit write for the custom escape hatch only.

        The operator-verified custom topic has no known telemetry/mode mapping,
        so no mode properties and no expected-property confirmation set are
        attached.
        """

        message_id = next_power_message_id()
        message = build_output_limit_message(
            protocol,
            topic_family=self._topic_family,
            product_key=self._product_key,
            device_id=self._device_id,
            output_limit_w=target_w,
            write_topic=self._write_topic,
            message_id=message_id,
            qos=CONTROL_PUBLISH_QOS,
        )
        if message is None:
            raise _WriteBlocked("outputLimit", "no_write_protocol")
        return message, message_id, operation_for_target(target_w), None

    # --- command lifecycle: replies, timeout, telemetry confirmation ---------

    def _reply_contract(self):
        """The verified reply contract for this device's resolved write profile.

        Selected from the pinned hardware profile's ``power_write_profile`` — never
        from the topic family. A device with no valid writable profile carries the
        no-acknowledgement contract (no reply subscription).
        """

        from ems.mqtt_control.reply_contracts import (
            NO_ACK_REPLY_CONTRACT,
            reply_contract_for_write_profile,
        )

        profile = self._power_profile
        if profile is None or self._hardware_profile_invalid:
            return NO_ACK_REPLY_CONTRACT
        return reply_contract_for_write_profile(profile.power_write_profile)

    def reply_topics(self):
        """Verified reply topic filter(s) this device's replies arrive on.

        Constructed from the resolved write profile's reply contract:
        ``function/invoke/reply`` (leading-slash family: prefixed with ``/``) for
        legacy automation, and nothing for a profile with no verified
        acknowledgement contract. Correlation is still by payload (messageId +
        deviceId), so the topic set is only a coarse subscription filter. Returns
        an empty tuple when the device is not addressable or has no ack contract.
        """

        if not (self._product_key and self._device_id):
            return ()
        contract = self._reply_contract()
        if not contract.reply_suffixes:
            return ()
        from ems.zendure_mqtt.topics import FAMILY_LEGACY_JSON_ALT

        base = "" if self._topic_family == FAMILY_LEGACY_JSON_ALT else "iot"
        prefix = f"{base}/{self._product_key}/{self._device_id}"
        return tuple(f"{prefix}/{suffix}" for suffix in contract.reply_suffixes)

    @_serialized
    def handle_reply(self, payload):
        """Correlate a device reply to the active command. Return whether applied.

        A wrong-id, wrong-device, stale, duplicate or post-timeout reply is
        ignored and can never change a command's outcome. A broker publish is
        never treated as acceptance — only a correlated success reply is.
        """

        record = self._active_command
        if record is None:
            return False
        if not self._reply_contract().supports_acknowledgement:
            # No verified reply contract: a reply can never acknowledge here.
            return False
        reply = _coerce_reply(payload)
        if reply is None:
            return False
        now = time.monotonic()
        applied = apply_reply(record, reply, now_monotonic=now)
        if applied:
            if record.acknowledged:
                log_event(
                    logging.INFO,
                    "device_command_acknowledged",
                    **self._command_log_fields(record),
                )
            else:
                log_event(
                    logging.WARNING,
                    "device_command_rejected",
                    response_code=record.response_code,
                    **self._command_log_fields(record),
                )
            if record.state == STATE_ACKNOWLEDGED and not (
                self._confirmation_policy().telemetry_confirmation_supported
            ):
                # No reliable telemetry confirmation for this profile: the ack is
                # the strongest honest signal — complete now, don't hold the slot.
                complete_unconfirmed(record, now_monotonic=now)
            self._last_command_state = record.state
            if record.is_terminal:
                self._settle_broker_delivery(record, now)
                self._active_command = None
                self._active_correlation_id = None
                self._flush_pending_target(now)
        return applied

    def _confirmation_policy(self):
        """Resolve this device's telemetry-confirmation policy from its profile."""

        profile = self._power_profile
        write_profile = (
            profile.power_write_profile
            if profile is not None and not self._hardware_profile_invalid
            else None
        )
        return resolve_confirmation_policy(
            write_profile,
            timeout_seconds=self._confirmation_timeout_s,
            tolerance_w=self._confirmation_tolerance_w,
            supported_override=self._telemetry_confirmation_override,
        )

    def _expire_active_command(self, now_monotonic):
        # A late PUBACK for an already-retired command is settled every cycle,
        # independently of whether a command currently occupies the active slot.
        # Never publishes the pending target: the controller has not decided this cycle yet.
        self._reconcile_terminal_delivery(now_monotonic)
        record = self._active_command
        if record is None:
            return
        self._settle_broker_delivery(record, now_monotonic)
        supports_ack = self._reply_contract().supports_acknowledgement
        policy = self._confirmation_policy()
        released = False
        if supports_ack:
            # Ack-capable profile: a published command waits for its reply (ack
            # timeout), then an acknowledged command waits for confirmation.
            released = apply_timeout(
                record,
                now_monotonic=now_monotonic,
                timeout_s=self._command_ack_timeout_s,
            )
            if not released and policy.telemetry_confirmation_supported:
                released = apply_confirmation_timeout(
                    record,
                    now_monotonic=now_monotonic,
                    timeout_s=self._confirmation_timeout_s,
                )
        elif policy.telemetry_confirmation_supported:
            # No-ack, confirmable profile: no acknowledgement is ever coming, so
            # the confirmation deadline runs from the publish. It reaches
            # confirmation_timed_out — never a dishonest ack timed_out.
            released = apply_confirmation_timeout(
                record,
                now_monotonic=now_monotonic,
                timeout_s=self._confirmation_timeout_s,
                from_published=True,
            )
        if released:
            self._last_command_state = record.state
            self._active_command = None
            self._active_correlation_id = None
            if record.published_monotonic is not None:
                self._remember_unconfirmed_own_target(record.target_w)
            if record.state == STATE_CONFIRMATION_TIMED_OUT:
                log_event(
                    logging.WARNING,
                    "confirmation_timed_out",
                    **self._command_log_fields(record),
                )
            elif record.state == STATE_TIMED_OUT:
                log_event(
                    logging.WARNING,
                    "device_command_ack_timed_out",
                    **self._command_log_fields(record),
                )

    def _confirm_from_snapshot(self, state, snapshot, now_monotonic):
        record = self._active_command
        if record is None or record.confirmed:
            return
        policy = self._confirmation_policy()
        if not policy.telemetry_confirmation_supported:
            return
        # The confirmation metric must actually be present in this snapshot: a
        # missing field that ``parse_device`` defaults to 0 must never confirm a
        # command — especially a 0 W stop, which a defaulted 0 would falsely
        # confirm from telemetry that never reported the output.
        metrics = getattr(snapshot, "metrics", None)
        if not isinstance(metrics, dict) or policy.confirmation_metric not in metrics:
            record.confirmation_block_reason = (
                f"{policy.confirmation_metric}: not_observed"
            )
            return
        # An ack-capable profile only confirms an already-acknowledged command;
        # a no-ack profile confirms its published command directly from telemetry.
        allow_from_published = not self._reply_contract().supports_acknowledgement
        telemetry_monotonic = getattr(snapshot, "last_seen_monotonic", None)
        metric_monotonic = getattr(snapshot, "metric_monotonic", None)
        observed_metrics = getattr(snapshot, "observed_metrics", None)
        if record.expected_properties:
            confirmed = confirm_from_expected_properties(
                record,
                metrics,
                tolerance_w=policy.confirmation_tolerance_w,
                now_monotonic=now_monotonic,
                telemetry_monotonic=telemetry_monotonic,
                metric_monotonic=metric_monotonic,
                snapshot_observed_keys=observed_metrics,
                allow_from_published=allow_from_published,
            )
        else:
            # Confirm against the raw property. ``parse_device`` intentionally
            # defaults falsy values for runtime telemetry, which must not turn an
            # invalid False/None/empty observation into a valid 0 W confirmation.
            observed = metrics.get(policy.confirmation_metric)
            trusted_metric_time = None
            if (
                isinstance(metric_monotonic, dict)
                and policy.confirmation_metric in metric_monotonic
            ):
                trusted_metric_time = metric_monotonic.get(policy.confirmation_metric)
            elif (
                isinstance(observed_metrics, (set, frozenset, list, tuple))
                and policy.confirmation_metric in observed_metrics
            ):
                trusted_metric_time = telemetry_monotonic
            confirmed = confirm_from_telemetry(
                record,
                observed,
                tolerance_w=policy.confirmation_tolerance_w,
                now_monotonic=now_monotonic,
                telemetry_monotonic=trusted_metric_time,
                metric_key=policy.confirmation_metric,
                allow_from_published=allow_from_published,
            )
        if confirmed:
            # Fold in a PUBACK already observed by confirmation time before the
            # command leaves the active slot; a later one is reconciled per cycle.
            self._settle_broker_delivery(record, now_monotonic)
            self._last_command_state = record.state
            self._active_command = None
            self._active_correlation_id = None
            self._note_local_confirmation(record, now_monotonic)
            elapsed_ms = (
                (now_monotonic - record.published_monotonic) * 1000.0
                if record.published_monotonic is not None
                else None
            )
            log_event(
                logging.INFO,
                "telemetry_confirmed",
                elapsed_ms=round(elapsed_ms, 1) if elapsed_ms is not None else None,
                confirmation_metric=policy.confirmation_metric,
                **self._command_log_fields(record),
            )

    def _note_local_confirmation(self, record, now_monotonic):
        """A locally confirmed target resets foreign-writer suspicion."""

        self._last_confirmed_target = record.target_w
        self._last_confirmed_monotonic = now_monotonic
        self._unconfirmed_own_targets.clear()
        self._foreign_streak = 0
        self._foreign_last_observed_monotonic = None
        self._external_control_suspected = None

    def _note_ignored_report_values(self, names):
        """Keep which report values were dropped, and name each one once.

        Only fields ``parse_device`` reads are traced: a closed set, so a broker
        client inventing metric names can neither flood the log nor grow this,
        and derived or textual metrics nobody reads as numbers are not reported.
        """

        self._ignored_report_values = names
        for name in names:
            if name in self._ignored_report_values_named:
                continue
            self._ignored_report_values_named.add(name)
            log_event(
                logging.INFO,
                "mqtt_report_value_ignored",
                device=self.name,
                metric=name,
                reason="not_a_usable_number",
            )

    def _release_superseded(self, record):
        """Free the slot of a command a newer one replaced before it was confirmed."""

        self._last_command_state = record.state
        self._active_command = None
        self._active_correlation_id = None
        if record.published_monotonic is not None:
            self._remember_unconfirmed_own_target(record.target_w)

    def _remember_unconfirmed_own_target(self, target_w):
        """Remember an own target that left the slot unconfirmed; keep the last two.

        A published command leaves the slot by a confirmation or acknowledgement
        timeout, or because a newer target superseded or preempted it, and the
        next is published only after it has left, in publish order. Once the
        slot is free the device can still legitimately report the target that
        left it last, or the one before it when the last never landed. A target
        sent again is a command again and counts again. An older unconfirmed
        own target needs two newer commands lost in a row, so a report of it
        counts as foreign evidence instead of being excused until the next
        confirmation.
        """

        self._unconfirmed_own_targets.append(target_w)

    def _detect_external_control(self, snapshot):
        """Conservatively flag a foreign writer overwriting a confirmed target.

        Requires: no local command in flight, a previously *confirmed* local
        target, and at least two successive newer telemetry reports that show
        neither that target nor the last two own targets released unconfirmed
        since, which the device may apply late -- for a discharge its
        ``outputLimit``, for a charge the report a charging device gives (see
        ``_reports_own_target``). Only a finite number the report carried
        counts; a missing value is not read as 0 W. Reports evidence only —
        never claims which controller is responsible.
        """

        if self._active_command is not None or self._last_confirmed_target is None:
            return
        metrics = getattr(snapshot, "metrics", None)
        if not isinstance(metrics, dict) or "outputLimit" not in metrics:
            return
        times = getattr(snapshot, "metric_monotonic", None)
        observed_time = None
        if isinstance(times, dict):
            observed_time = times.get("outputLimit")
        if observed_time is None:
            observed_time = getattr(snapshot, "last_seen_monotonic", None)
        if observed_time is None:
            return
        if (
            self._last_confirmed_monotonic is not None
            and observed_time <= self._last_confirmed_monotonic
        ):
            return
        if (
            self._foreign_last_observed_monotonic is not None
            and observed_time <= self._foreign_last_observed_monotonic
        ):
            return
        observed = metrics.get("outputLimit")
        if (
            isinstance(observed, bool)
            or not isinstance(observed, (int, float))
            or not math.isfinite(observed)
        ):
            return
        tolerance = self._confirmation_policy().confirmation_tolerance_w
        own_targets = {self._last_confirmed_target, *self._unconfirmed_own_targets}
        if any(
            _reports_own_target(metrics, observed, target, tolerance)
            for target in own_targets
        ):
            self._foreign_streak = 0
            self._foreign_last_observed_monotonic = observed_time
            return
        self._foreign_streak += 1
        self._foreign_last_observed_monotonic = observed_time
        if self._foreign_streak >= 2 and self._external_control_suspected is None:
            self._external_control_suspected = {
                "expected_w": self._last_confirmed_target,
                "observed_w": int(observed),
                "observations": self._foreign_streak,
            }
            log_event(
                logging.WARNING,
                "external_control_suspected",
                device=self.name,
                source=self.source,
                broker_ref=self.broker_ref,
                expected_w=self._last_confirmed_target,
                observed_w=int(observed),
                observations=self._foreign_streak,
            )

    def _command_log_fields(self, record):
        """Secret-free structured fields identifying one command."""

        return {
            "device": self.name,
            "source": self.source,
            "broker_ref": self.broker_ref,
            "hardware_profile": self.hardware_profile,
            "operation": record.operation,
            "target_w": record.target_w,
            "message_id": record.message_id,
            "command_state": record.state,
            "broker_delivery": record.broker_delivery,
            "confirmation_block_reason": record.confirmation_block_reason,
        }

    def _control_capability(self):
        """Resolve this device's power-write capability for diagnostics.

        Returns ``(supported, power_write_profile, supported_operations,
        block_reason)``. The pinned profile plus the broker profile's source are
        the authority; an unknown pinned profile and the explicit custom escape
        hatch are handled explicitly.
        """

        from ems.mqtt_control.power_capability import (
            BLOCK_HARDWARE_PROFILE_MISSING,
            BLOCK_HARDWARE_PROFILE_UNKNOWN,
            resolve_power_write_capability,
        )

        if self._hardware_profile_invalid:
            return False, None, (), BLOCK_HARDWARE_PROFILE_UNKNOWN
        if self._power_profile is not None:
            cap = resolve_power_write_capability(
                topic_family=self._topic_family,
                hardware_profile=self.hardware_profile,
                broker_source=self.source,
            )
            return (
                cap.supported,
                cap.write_profile,
                tuple(sorted(cap.supported_operations)),
                cap.block_reason,
            )
        if self.write_protocol is not None:
            # Operator-verified explicit escape hatch: properties/write output.
            return True, None, (OPERATION_DISCHARGE, OPERATION_IDLE), None
        return False, None, (), BLOCK_HARDWARE_PROFILE_MISSING

    def _write_addressable(self):
        """Whether this device has valid write identifiers to publish a command."""

        if self._product_key and self._device_id:
            return True
        return bool(isinstance(self._write_topic, str) and self._write_topic.strip())

    def _effective_write_topic_info(self):
        """Resolve the topic control writes actually use, its source and staleness.

        A pinned profile always publishes to the canonical ``iot/…`` topic; only
        the custom escape hatch uses the explicit ``mqtt.write_topic``. A stored
        ``write_topic`` on a profile-backed device is obsolete: it is ignored by
        the builder and reported here so diagnostics/migration can surface it.
        """

        has_stored = bool(
            isinstance(self._write_topic, str) and self._write_topic.strip()
        )
        is_custom = (
            self._power_profile is None
            and self.write_protocol == PROTOCOL_CUSTOM_PROPERTIES_WRITE
        )
        if is_custom:
            topic = self._write_topic.strip() if has_stored else None
            return topic, "custom_explicit", False
        topic = canonical_profile_write_topic(self._product_key, self._device_id)
        # A stored write_topic on a profile-backed device is obsolete: the
        # canonical topic wins and the override is only cosmetic config residue.
        return topic, "canonical_profile", has_stored

    def _confirmation_deadline(self, active):
        """Absolute monotonic deadline for confirming an in-flight command.

        Measured from the acknowledgement for an ack-capable profile, and from
        the publish for a no-ack, telemetry-confirmable profile (which has no
        acknowledgement to wait for).
        """

        if active is None:
            return None
        if not self._confirmation_policy().telemetry_confirmation_supported:
            return None
        if (
            active.state == STATE_ACKNOWLEDGED
            and active.acknowledged_monotonic is not None
        ):
            return active.acknowledged_monotonic + self._confirmation_timeout_s
        if (
            active.state == STATE_PUBLISHED
            and active.published_monotonic is not None
            and not self._reply_contract().supports_acknowledgement
        ):
            return active.published_monotonic + self._confirmation_timeout_s
        return None

    @_serialized
    def describe(self, *, now_monotonic=None):
        """Credential-free control-device status for diagnostics/status output.

        Explicit ``control_requested``/``control_supported``/``control_ready``
        fields replace an ambiguous single flag, and the operations the adapter
        supports are reported beside the operations the automatic controller
        emits; it charges only while AC charging is switched on.
        """

        if now_monotonic is not None:
            self._expire_active_command(now_monotonic)
        status = self._service.snapshot_status(
            self._device_id, now_monotonic=now_monotonic
        )
        gate = cfg.resolve_write_gate(self.control_gate)
        supported, write_profile, supported_ops, block_reason = (
            self._control_capability()
        )
        reachable = [op for op in supported_ops if op in _CONTROLLER_EMITTED_OPERATIONS]
        # Static eligibility (control_supported) vs live readiness (control_ready):
        # readiness additionally requires the write gate, a connected broker, valid
        # write identifiers and fresh telemetry. control_ready is never true while
        # the broker is disconnected.
        broker_connected = bool(getattr(self._service, "connected", False))
        telemetry_fresh = bool(status.is_fresh)
        identifiers_valid = self._write_addressable()
        control_ready = bool(
            supported
            and gate.gate_enabled
            and broker_connected
            and identifiers_valid
            and telemetry_fresh
        )
        active = self._active_command
        confirmation_deadline = self._confirmation_deadline(active)
        last = self._last_command
        last_command = last.snapshot() if last else None
        effective_topic, topic_source, write_topic_obsolete = (
            self._effective_write_topic_info()
        )

        def _age(stamp):
            if stamp is None or now_monotonic is None:
                return None
            return round(now_monotonic - stamp, 3)

        last_local_submit_age_s = _age(last.published_monotonic) if last else None
        last_broker_delivery = last.broker_delivery if last else None
        last_broker_delivery_age_s = _age(last.delivered_monotonic) if last else None
        last_telemetry_confirmation_age_s = _age(self._last_confirmed_monotonic)
        unresolved = [
            record
            for record in self._command_evidence.values()
            if record.broker_delivery == "pending"
        ]
        unresolved_ages = [
            age
            for record in unresolved
            if (age := _age(record.published_monotonic)) is not None
        ]
        return {
            "name": self.name,
            "broker_ref": self.broker_ref,
            "hardware_profile": self.hardware_profile,
            "hardware_generation": self._hardware_generation(),
            "power_write_profile": write_profile,
            "supported_operations": list(supported_ops),
            "controller_reachable_operations": reachable,
            "source": self.source,
            "topic_family": self._topic_family,
            "effective_write_topic": effective_topic,
            "effective_write_topic_source": topic_source,
            "write_topic_obsolete": write_topic_obsolete,
            "last_local_submit_age_seconds": last_local_submit_age_s,
            "last_broker_delivery": last_broker_delivery,
            "last_broker_delivery_age_seconds": last_broker_delivery_age_s,
            "last_telemetry_confirmation_age_seconds": last_telemetry_confirmation_age_s,
            "recent_unresolved_delivery_count": len(unresolved),
            "oldest_unresolved_delivery_age_seconds": (
                max(unresolved_ages) if unresolved_ages else None
            ),
            # Explicit control state (control_enabled kept for compatibility).
            "control_requested": True,
            "control_supported": supported,
            "control_ready": control_ready,
            "control_block_reason": block_reason,
            # Kept for compatibility: this entry is a configured control device.
            # ``control_ready`` is the authoritative gate/capability-aware state.
            "control_enabled": True,
            # Structured correlated command result (Phase 13). last_command_state
            # is kept for compatibility; last_command carries the correlation.
            "last_command_state": self._last_command_state,
            "last_command": last_command,
            "active_command": active.snapshot() if active is not None else None,
            "pending_target": self._pending_target,
            "last_confirmed_target_w": self._last_confirmed_target,
            "ignored_report_values": list(self._ignored_report_values),
            "external_control_suspected": bool(self._external_control_suspected),
            "external_control_detail": self._external_control_suspected,
            "confirmation_deadline": confirmation_deadline,
            "command_ack_timeout_seconds": self._command_ack_timeout_s,
            "confirmation_timeout_seconds": self._confirmation_timeout_s,
            "telemetry_confirmation_supported": (
                self._confirmation_policy().telemetry_confirmation_supported
            ),
            "write_protocol": self.write_protocol,
            "write_gate": gate.gate_name,
            "write_gate_enabled": gate.gate_enabled,
            # Live readiness inputs (see control_ready above).
            "broker_connected": broker_connected,
            "telemetry_fresh": telemetry_fresh,
            "connected": broker_connected,
            "state": status.state,
            "age_seconds": round(status.age_seconds, 3) if status.age_seconds is not None else None,
        }

    def _hardware_generation(self):
        """Display/telemetry generation for this device's transport (or ``None``).

        A generation is a display/telemetry grouping only, resolved from the
        observed topic family; it never authorizes control.
        """

        from ems.config_catalog import ZENDURE_MQTT_GENERATIONS

        family = str(self._topic_family or "").strip()
        for gen_id, profile in ZENDURE_MQTT_GENERATIONS.items():
            if profile.get("topic_family") == family:
                return gen_id
        return None

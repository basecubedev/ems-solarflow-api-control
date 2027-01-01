# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A declared config key that reaches nothing is invisible until someone relies on it.

Two device keys shipped this way: `ac_charge_enabled` and `max_charge_power_w`
were both documented, schema-validated and editable in the Admin console, and
neither was passed to the device object by either transport. Nothing failed --
the values were simply ignored, and `resolve_max_charge_power_w`'s "an explicit
setting always wins" was dead code that its own docstring advertised as the way
to unblock an unidentified device.

Code review is a poor net for this. A reviewer reads what is written, and this
class of defect is something *missing*: the wiring that was never added. What
catches it is walking one authority and asserting the other side honours every
entry, which is what this module does.
"""

import inspect

import pytest

from ems.clients import ZendureClient
from ems.config_catalog import _SECTIONS, DEVICE_LINK_FIELD_KEYS
from ems.zendure_mqtt.device_client import ZendureMqttDeviceClient
from tests.helpers.controller import controller_sources

pytestmark = [
    pytest.mark.contract,
    pytest.mark.config,
]

# Keys that legitimately do not reach a client constructor, each with the reason
# it does not. Adding a name here is a deliberate statement, not a way to make a
# failure go away.
NOT_A_CONSTRUCTOR_ARGUMENT = {
    # The device's identity, not a setting: the caller resolves it and passes it
    # positionally under a different name.
    "name": {"http", "mqtt"},
    # An MQTT device is addressed by route and topic, never by IP.
    "ip": {"mqtt"},
    # The MQTT client takes the serial as `serial_number`, and distinguishes a
    # real one from a route-id fallback.
    "sn": {"mqtt"},
    # Read by the winter reserve from the device's config entry by name
    # (`cfg.device_config_entry`), never by a client; tests/test_winter_policies.py
    # holds that a device's override decides its policy.
    "winter_policy": {"http", "mqtt"},
    # Read by the dashboard tile and the InfluxDB history from the device's
    # config entry by name, never by a client, so the control path reads the
    # report as it is; tests/test_unused_pv_inputs.py holds both ends.
    "unused_pv_inputs": {"http", "mqtt"},
    **{key: {"http", "mqtt"} for key in DEVICE_LINK_FIELD_KEYS},
}


def declared_device_fields():
    """Every ``devices[].*`` key the config catalogue declares."""

    found = set()

    def walk(node):
        if isinstance(node, dict):
            path = node.get("path")
            if isinstance(path, str) and path.startswith("devices[]."):
                found.add(path.split(".", 1)[1])
            for value in node.values():
                walk(value)
        elif isinstance(node, (list, tuple)):
            for value in node:
                walk(value)

    walk(_SECTIONS)
    return found


@pytest.mark.parametrize(
    "transport,client",
    [("http", ZendureClient), ("mqtt", ZendureMqttDeviceClient)],
)
def test_every_declared_device_key_reaches_the_device(transport, client):
    accepted = set(inspect.signature(client.__init__).parameters)

    unreachable = sorted(
        field
        for field in declared_device_fields()
        if field not in accepted
        and transport not in NOT_A_CONSTRUCTOR_ARGUMENT.get(field, set())
    )

    assert unreachable == [], (
        f"{transport}: these config keys are declared to operators but never "
        f"reach the device object, so setting them does nothing: {unreachable}"
    )


def test_the_catalogue_actually_declares_the_charge_keys():
    """Guards the guard: an empty walk would make the test above vacuous."""

    declared = declared_device_fields()

    assert "ac_charge_enabled" in declared
    assert "max_charge_power_w" in declared
    assert len(declared) >= 10


def test_an_explicit_charge_limit_beats_a_device_that_reports_none():
    """The precedence its docstring promises, end to end from the config value.

    This was unreachable: with no attribute on the device, the explicit branch
    could never be taken, and a device reporting no ceiling could not be
    unblocked at all.
    """

    from types import SimpleNamespace

    from ems.ac_charge_control import resolve_max_charge_power_w

    silent_device = SimpleNamespace(charge_max_limit_w=None)
    explicit = ZendureClient(
        "WR1", "192.0.2.10", "SN", None, 15, 100, 1, None,
        800, 1.0, 1.0, 1.0, max_charge_power_w=400,
    )
    unset = ZendureClient(
        "WR2", "192.0.2.11", "SN", None, 15, 100, 1, None, 800, 1.0, 1.0, 1.0
    )

    assert resolve_max_charge_power_w(explicit, silent_device) == 400
    assert resolve_max_charge_power_w(unset, silent_device) == 0
    # Still capped by what the device reports for itself.
    assert resolve_max_charge_power_w(
        ZendureClient(
            "WR3", "192.0.2.12", "SN", None, 15, 100, 1, None,
            800, 1.0, 1.0, 1.0, max_charge_power_w=5000,
        ),
        SimpleNamespace(charge_max_limit_w=1000),
    ) == 1000


def test_every_model_the_owner_catalogue_names_resolves_to_a_profile():
    """A product name that resolves to nothing leaves the device telemetry-only.

    The same class again, one layer down: the device reports its model, the
    registry does not recognise the spelling, and the EMS quietly never controls
    it. Found "SolarFlow Hub 1200" (the 2000 carried the prefixed alias, the 1200
    did not) and both Mix models this way.
    """

    from ems.mqtt_control.zendure_profiles import resolve_hardware_profile

    catalogue = [
        "SolarFlow 800",
        "SolarFlow 800 Pro",
        "SolarFlow 800 Pro 2",
        "SolarFlow 800 Plus",
        "Hyper 2000",
        "SolarFlow Hub 1200",
        "SolarFlow Hub 2000",
        "ACE 1500",
        "SolarFlow 2400 AC",
        "SolarFlow 2400 AC+",
        "SolarFlow 1600 AC+",
        "SolarFlow 2400 Pro",
        "AIO 2400",
        "SolarFlow Mix 3000 AC+",
        "SolarFlow Mix 4000 AC+",
    ]

    unresolved = [name for name in catalogue if resolve_hardware_profile(name) is None]

    assert unresolved == [], (
        "these models are in the device catalogue but no profile recognises the "
        f"name, so such a device stays telemetry-only: {unresolved}"
    )


# Every property name a SolarFlow 800 Pro 2 reports from /properties/report,
# read live on 2026-09-14. Names only -- no values, so nothing here identifies a
# device or carries a credential (the report does contain a `pass` field).
#
# The earlier version of this list held 17 names taken from the AC-charge probe,
# which had recorded a WATCHED subset rather than the whole report. It therefore
# claimed to check what the device sends while checking a third of it, and
# `chargeMaxLimit` -- the value that sets how much a device charges, without
# which only the model rating applies -- was outside it. Extend this when another model is read; that is what makes
# the check grow with the fleet.
OBSERVED_ON_HARDWARE = {
    "BatVolt",
    "Fanmode",
    "Fanspeed",
    "IOTState",
    "OTAState",
    "VoltWakeup",
    "acMode",
    "acStatus",
    "batCalTime",
    "bindstate",
    "chargeMaxLimit",
    "dataReady",
    "dcStatus",
    "electricLevel",
    "factoryModeState",
    "faultLevel",
    "gridInputPower",
    "gridOffMode",
    "gridOffPower",
    "gridReverse",
    "gridStandard",
    "gridState",
    "heatState",
    "hyperTmp",
    "inputLimit",
    "inverseMaxPower",
    "is_error",
    "lampSwitch",
    "minSoc",
    "oldMode",
    "outputHomePower",
    "outputLimit",
    "outputPackPower",
    "packInputPower",
    "packNum",
    "packState",
    "pass",
    "phaseSwitch",
    "pvStatus",
    "remainOutTime",
    "reverseState",
    "rssi",
    "smartMode",
    "socCompSwitch",
    "socLimit",
    "socSet",
    "socStatus",
    "solarInputPower",
    "solarPower1",
    "solarPower2",
    "solarPower3",
    "solarPower4",
    "ts",
    "tsZone",
    "writeRsp",
}

# Reported and deliberately not carried into DeviceState, grouped by why.
DELIBERATELY_UNREAD = {
    # Cloud/lifecycle bookkeeping, none of it a control input.
    "IOTState", "OTAState", "bindstate", "dataReady", "factoryModeState",
    "ts", "tsZone", "writeRsp",
    # Device features the EMS does not implement. Reading them would imply it
    # has an opinion about them.
    "VoltWakeup", "gridOffPower", "gridStandard", "oldMode",
    "phaseSwitch", "socCompSwitch",
    # PV presence is derived from solarInputPower, a power rather than an enum
    # and already the basis for every PV decision; a second, coarser signal for
    # the same fact would be a competing authority.
    "pvStatus",
    # The device's own output rating. Config carries max_power, which an
    # operator may deliberately set lower than the hardware allows -- taking the
    # device's word would override that.
    "inverseMaxPower",
}


def test_every_property_real_hardware_reports_is_read_or_explicitly_ignored():
    """The largest miss of 2026-09-14 was a field nobody read.

    `gridInputPower` -- the measured AC input -- was in the hardware probe from
    the day before and was mapped nowhere, so a charging device reported
    `output == 0` and four surfaces showed it as idle. Nothing failed; the field
    was simply absent, which is why walking the observed set is what finds it.
    """

    from ems.diagnostics import diagnose_reported_property_names

    # Distinct non-zero values so that dropping any one name changes what
    # parse_device produces; a field read into a 0 default would otherwise look
    # unread. Reuses the same check `diagnose --hardware` runs on real hardware,
    # so the test and the field report can never disagree about what "read"
    # means.
    payload = {
        "properties": {
            name: index + 1 for index, name in enumerate(sorted(OBSERVED_ON_HARDWARE))
        }
    }
    unread = sorted(
        set(diagnose_reported_property_names(payload)["unmapped"]) - DELIBERATELY_UNREAD
    )

    assert unread == [], (
        "real hardware reports these and parse_device maps none of them, so "
        f"nothing downstream can see them: {unread}"
    )

    # Guards the guard: a typo in the ignore list must not silently widen it.
    assert DELIBERATELY_UNREAD <= OBSERVED_ON_HARDWARE
    # And the other way: a field parse_device reads is not one it leaves unread.
    from ems.models import DEVICE_STATE_PROPERTIES

    assert DELIBERATELY_UNREAD.isdisjoint(DEVICE_STATE_PROPERTIES)


# Where each AC-charging setting is consumed. A key in the defaults that is in
# no one's hands is a setting an operator can change with no effect, which is
# how `charge_ramp_up_w_per_cycle` and `charge_ramp_down_w_per_cycle` shipped in
# the template while the decision not to build a second ramp stood in the design
# record. Adding a key means naming its consumer here.
AC_CHARGE_SETTING_CONSUMERS = {
    "enabled": "cfg.ac_charge_control_enabled, runtime-toggleable",
    "charge_start_w": "ChargeDirectionSettings.start_w",
    "charge_hysteresis_w": "cfg.ac_charge_stop_w -> ChargeDirectionSettings.stop_w",
    "entry_confirm_cycles": "ChargeDirectionSettings.entry_confirm_cycles",
    "entry_window_cycles": "ChargeDirectionSettings.entry_window_cycles",
    "max_charge_entries_per_hour": "ChargeDirectionSettings.max_entries_per_hour",
    "exit_confirm_cycles": "ChargeDirectionSettings.exit_confirm_cycles",
    "exit_import_w": "ChargeDirectionSettings.exit_import_w",
    "min_device_charge_w": "ChargeDirectionSettings.min_device_charge_w -> allocate_charge_targets",
    "hold_charge_w": "ChargeDirectionSettings.held_charge_w -> allocate_charge_targets, charge_targets_held",
    "max_total_charge_power_w": "EMSController.commanded_total_floor_w",
    "surplus_export_devices": "surplus_export.settings_from_config -> plan_surplus_export",
    "surplus_export_min_headroom_percent": "surplus_export.settings_from_config -> plan_surplus_export",
    "surplus_export_limit_w": "surplus_export.settings_from_config -> _export_limit_clock",
    "surplus_export_limit_seconds": "surplus_export.settings_from_config -> _export_limit_clock",
    "surplus_export_hold_minutes": "surplus_export.settings_from_config -> _export_limit_clock",
}


def test_every_ac_charge_setting_has_a_consumer():
    from ems.config import AC_CHARGE_CONTROL_DEFAULTS

    declared = set(AC_CHARGE_CONTROL_DEFAULTS)
    named = set(AC_CHARGE_SETTING_CONSUMERS)

    assert declared - named == set(), (
        "these settings are shipped to operators with nobody reading them: "
        f"{sorted(declared - named)}"
    )
    assert named - declared == set(), (
        f"these consumers name a setting that no longer exists: {sorted(named - declared)}"
    )


def test_the_named_thresholds_actually_reach_the_direction_settings():
    """Naming a consumer is a claim; this checks the two that carry a number."""

    from ems import config as cfg
    from ems.controller import EMSController

    class _Runtime:
        data = {
            "ac_charge_control": {
                "enabled": True,
                "charge_start_w": 321,
                "charge_hysteresis_w": 21,
                "entry_confirm_cycles": 4,
                "entry_window_cycles": 9,
                "max_charge_entries_per_hour": 7,
                "exit_confirm_cycles": 3,
                "exit_import_w": 1500,
                "min_device_charge_w": 80,
                "hold_charge_w": 30,
            }
        }

    previous = cfg.AC_CHARGE_CONTROL_CONFIG
    cfg.AC_CHARGE_CONTROL_CONFIG = dict(previous, **_Runtime.data["ac_charge_control"])
    try:
        controller = EMSController.__new__(EMSController)
        controller.runtime_state = None
        settings = controller.charge_settings()
    finally:
        cfg.AC_CHARGE_CONTROL_CONFIG = previous

    assert settings.start_w == 321
    # The lower edge is derived, never configured: start minus hysteresis.
    assert settings.stop_w == 300
    assert settings.entry_confirm_cycles == 4
    assert settings.entry_window_cycles == 9
    assert settings.max_entries_per_hour == 7
    assert settings.exit_confirm_cycles == 3
    assert settings.exit_import_w == 1500
    assert (settings.min_device_charge_w, settings.held_charge_w) == (80, 30)


def declared_section_fields(prefix):
    """Every ``<prefix>.*`` key the Admin config catalogue offers."""

    found = set()

    def walk(node):
        if isinstance(node, dict):
            path = node.get("path")
            if isinstance(path, str) and path.startswith(f"{prefix}."):
                found.add(path.split(".", 1)[1])
            for value in node.values():
                walk(value)
        elif isinstance(node, (list, tuple)):
            for value in node:
                walk(value)

    walk(_SECTIONS)
    return found


def test_the_admin_editor_offers_exactly_the_settings_that_exist():
    """A third list, and it had already drifted.

    Removing `charge_ramp_up_w_per_cycle` and `charge_ramp_down_w_per_cycle`
    from the defaults and both templates left them standing in the Admin field
    catalogue -- so the console went on offering two settings that changed
    nothing, which is the exact defect their removal was meant to end. Three
    places describing one set of settings need the pairing walked, not trusted.
    """

    from ems.config import AC_CHARGE_CONTROL_DEFAULTS

    offered = declared_section_fields("ac_charge_control")
    real = set(AC_CHARGE_CONTROL_DEFAULTS)

    assert offered - real == set(), (
        "Admin offers settings that no longer exist: " f"{sorted(offered - real)}"
    )
    assert real - offered == set(), (
        "settings an operator cannot reach in Admin: " f"{sorted(real - offered)}"
    )


# Where AC-charging events are raised, and where an operator is told they exist.
EVENT_SOURCES = (
    *controller_sources(),
    "ems/ac_charge_control.py",
    "ems/config.py",
    "ems/simulation.py",
    "ems-solarflow-api-control.py",
)
EVENT_DOCS = ("docs/ac-charging.md", "docs/user/safety.md", "docs/cli.md")


def test_every_ac_charge_event_is_documented():
    """An event nobody is told about is a message into an empty room.

    `ac_charge_kept_across_stop` shipped undocumented -- the one line that says
    a device is still drawing from the grid after the operator stopped the EMS.
    The log names in the docs are what an operator greps for; a name the code
    raises and the docs omit cannot be looked up, and a name the docs promise
    and the code never raises sends someone hunting for a line that will never
    appear.
    """

    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]

    code = "".join((root / name).read_text(encoding="utf-8") for name in EVENT_SOURCES)
    # The log level is an expression in places, so match the event name only.
    raised = set(re.findall(r'log_event\(\s*[^,]+,\s*\n?\s*"(ac_charge[a-z_]*)"', code))
    raised |= set(
        re.findall(r'log_event\(\s*logging\.\w+,\s*"(ac_charge[a-z_]*)"', code)
    )
    assert raised, "no events found; the regex or the sources moved"

    documentation = "".join(
        (root / name).read_text(encoding="utf-8") for name in EVENT_DOCS
    )
    mentioned = set(re.findall(r"\b(ac_charge_[a-z_]+)\b", documentation))

    from ems.config import AC_CHARGE_CONTROL_DEFAULTS

    # Config keys and telemetry fields share the prefix and are not events.
    not_events = set(AC_CHARGE_CONTROL_DEFAULTS) | {
        "ac_charge_control",
        "ac_charge_enabled",
        "ac_charge_power_w",
        "ac_charge_regulator",
        "ac_charge_w",
        "ac_charge_kwh",
        "ac_charge_wh",
        "ac_charge_allocation",
        "ac_charge_share_too_small",
        "ac_charge_not_permitted",
        "ac_charge_no_ceiling",
        "ac_charge_held_by_full_charge_assist",
        "ac_charge_surplus",
    }
    mentioned -= not_events

    assert raised - mentioned == set(), (
        f"raised but nowhere documented: {sorted(raised - mentioned)}"
    )
    assert mentioned - raised == set(), (
        f"documented but never raised: {sorted(mentioned - raised)}"
    )

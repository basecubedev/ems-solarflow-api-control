#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Safe runtime-state editor for ems-solarflow-api-control."""

import argparse
import contextlib
import subprocess
import getpass
import json
import math
import os
import re
import sys
from datetime import datetime, timezone

from dashboard import auth as dashboard_auth
from ems.zendure import device_settings
from ems import runtime_commands
from ems.runtime_devices import device_serial, seed_unbuilt_devices
from ems.runtime_state import (
    RuntimeState,
    kept_runtime_state,
    last_good_runtime_state_path,
    read_last_good_runtime_state,
)


from ems.zendure_mqtt.builtin_broker import builtin_broker_view
from ems.paths import (
    BASE_DIR,
    CONTROL_STATUS_FILENAME,
    readable_live_file,
    root_config_waiting,
    resolve_config_path as resolve_ems_config_path,
    resolve_control_status_path,
    resolve_runtime_path,
    resolve_dashboard_auth_path,
    resolve_schedules_path,
)
from ems import schedule_cli
from ems import settings_cli
from ems.forecast import cli as forecast_cli
from ems.read_only_devices import is_read_only_device_config
from ems.zendure_mqtt.config_entries import is_zendure_mqtt_device_config
from ems.schedule_store import ScheduleStore
from ems.scheduler import local_zone

from ems.diagnostics import (
    diagnose_frost_placement,
    diagnose_json_file,
    diagnose_live_dir,
    diagnose_live_snapshot,
    diagnose_text,
    diagnose_write_support_bundle,
    run_control_diagnosis as run_control_diagnosis,
    run_control_quality_diagnosis as run_control_quality_diagnosis,
    run_deep_diagnosis as run_deep_diagnosis,
    run_diagnosis,
    run_hardware_diagnosis as run_hardware_diagnosis,
    run_install_diagnosis as run_install_diagnosis,
)

from ems import backup as backup_mod
from ems import config as config_mod
from ems import config_init as config_init_mod
from ems.cli_privilege import PrivilegeDropError, maybe_drop_privileges

TOP_LEVEL_COMMANDS = (
    "status",
    "settings",
    "get",
    "set",
    "system",
    "device",
    "winter",
    "ac-charge",
    "battery-care",
    "frost-recorder",
    "full-charge-assist",
    "schedule",
    "forecast",
    "dashboard",
    "influx",
    "diagnose",
    "grid-meter",
    "backup",
    "config",
    "interactive",
    "menu",
    "examples",
    "completion",
    "help",
)
BACKUP_ACTIONS = (
    "create",
    "restore",
    "inspect",
    "diff",
)
SYSTEM_ACTIONS = (
    "enable",
    "disable",
    "max-power",
    "loop-interval",
    "min-output-limit",
    "grid-target-discharge",
    "grid-target-charge",
)
DEVICE_ACTIONS = (
    "enable",
    "disable",
    "max-power",
    "offgrid",
    "pv-priority-factor",
    "ac-mode",
    "ac-charge",
    "ac-discharge",
    "ac-charge-power",
    "light",
    "fan",
    "buzzer",
    "auto-heat",
)
RUNTIME_EDIT_COMMANDS = frozenset(
    {
        "system",
        "device",
        "winter",
        "ac-charge",
        "battery-care",
        "frost-recorder",
        "full-charge-assist",
        "schedule",
        "set",
        "interactive",
        "menu",
    }
)
DEVICE_AC_MODE_ROLE_ALIASES = {
    "ac_output": "ac_output",
    "ac_input": "ac_input",
}
COMPLETION_SHELLS = ("bash", "zsh")
GLOBAL_VALUE_OPTIONS = ("--config", "--runtime-state", "--dashboard-auth")

TOP_LEVEL_EPILOG = """\
Command overview:
  status                         Show runtime-state.json
  settings [prefix]              List every operating value: value, range, default
  get <name>                     Show one setting and the file that holds it
  set <name> <value>             Change one operating value, taken at once
  system <action> [value]         Enable/disable EMS and tune global limits
  device <name> <action> [value]  Enable/disable devices and tune device values
  winter enable|disable|status    Toggle or inspect winter mode
  dashboard <command>             Manage dashboard write-mode authentication
  diagnose [--json]               Run read-only local diagnostics
  backup [create|restore|...]     Create/restore manual config backups
  interactive                     Open a menu for common runtime edits
  examples                        Print a longer command cookbook
  completion bash|zsh             Generate optional shell completion

Common examples:
  python3 emsctl.py interactive
  python3 emsctl.py status
  python3 emsctl.py system disable
  python3 emsctl.py system max-power 1200
  python3 emsctl.py device WR1 max-power 600
  python3 emsctl.py device WR1 offgrid eco
  python3 emsctl.py device WR1 ac-mode output
  python3 emsctl.py device WR1 ac-charge-power 200
  python3 emsctl.py winter enable
  python3 emsctl.py dashboard auth-status
  python3 emsctl.py diagnose
  python3 emsctl.py diagnose --deep
  python3 emsctl.py diagnose --hardware
  python3 emsctl.py diagnose --control
  python3 emsctl.py diagnose --control-quality --sample-seconds 60
  python3 emsctl.py diagnose --support-bundle

Tip:
  Run `python3 emsctl.py` for a short start screen.
  Use `python3 emsctl.py examples` for a longer command cookbook.
  Use `python3 emsctl.py completion bash` to generate shell completion.
"""

QUICK_HELP_TEXT = """\
EMS Control CLI

Usage:
  python3 emsctl.py <command> [options]

Start here:
  python3 emsctl.py status
  python3 emsctl.py diagnose
  python3 emsctl.py examples

Common commands:
  python3 emsctl.py status
  python3 emsctl.py interactive
  python3 emsctl.py examples

Diagnostics:
  python3 emsctl.py diagnose
      Run basic installation and runtime checks.
  python3 emsctl.py diagnose --deep
      Run extended runtime, database, log, and dashboard checks.
  python3 emsctl.py diagnose --hardware
      Run read-only hardware connectivity checks.
  python3 emsctl.py diagnose --control
      Explain current EMS control decisions.
  python3 emsctl.py diagnose --control-quality --sample-seconds 60
      Measure export/import quality, PV usage, and SOC balancing.
  python3 emsctl.py diagnose --support-bundle
      Create a redacted support bundle for GitHub issues.

  Use --json for machine-readable output.
  Use --output <path> together with --support-bundle.

Settings by name (no need to know which file holds them):
  python3 emsctl.py settings
  python3 emsctl.py settings system.output_control
  python3 emsctl.py get winter.months
  python3 emsctl.py set system.output_control.ramp_up_w_per_cycle 400

Runtime control:
  python3 emsctl.py system disable
  python3 emsctl.py system max-power 1200
  python3 emsctl.py device WR1 max-power 600
  python3 emsctl.py device WR1 ac-charge-power 200
  python3 emsctl.py device WR1 ac-mode input
  python3 emsctl.py device WR1 ac-discharge off
  python3 emsctl.py device WR1 offgrid eco

Dashboard:
  python3 emsctl.py dashboard auth-status
  python3 emsctl.py dashboard set-password

Backup / restore (config may contain secrets; database/InfluxDB hold history):
  python3 emsctl.py backup
  python3 emsctl.py backup create
  python3 emsctl.py backup create --type databases
  python3 emsctl.py backup restore data/backups/ems-config-manual-....tar.gz

More help:
  python3 emsctl.py --help
  python3 emsctl.py examples
  python3 emsctl.py diagnose --help
"""

EXAMPLES_TEXT = """\
EMS runtime control CLI examples

Interactive mode:
  python3 emsctl.py interactive

Status:
  python3 emsctl.py status

Settings by name:
  python3 emsctl.py settings
  python3 emsctl.py settings winter
  python3 emsctl.py settings devices.WR1 --json
  python3 emsctl.py get system.deadband
  python3 emsctl.py get grid_meter.ip
  python3 emsctl.py set winter.months 11,12,1,2
  python3 emsctl.py set system.output_control.ramp_up_w_per_cycle 400
  python3 emsctl.py set ac_charge_control.charge_start_w 200
  python3 emsctl.py set battery_full_charge_assist.force_time 13:30
  python3 emsctl.py set devices.WR1.ac_charge_enabled off

System runtime control:
  python3 emsctl.py system enable
  python3 emsctl.py system disable
  python3 emsctl.py system max-power 1200
  python3 emsctl.py system min-output-limit 35
  python3 emsctl.py system grid-target-discharge 10
  python3 emsctl.py system grid-target-charge -10
  python3 emsctl.py system loop-interval 5

Device runtime control:
  python3 emsctl.py device WR1 enable
  python3 emsctl.py device WR1 disable
  python3 emsctl.py device WR1 max-power 600
  python3 emsctl.py device WR1 ac-mode output
  python3 emsctl.py device WR1 ac-charge-power 200
  python3 emsctl.py device WR1 ac-mode input
  python3 emsctl.py device WR1 ac-charge-power 0
  python3 emsctl.py device WR1 ac-charge-power max
  python3 emsctl.py device WR1 pv-priority-factor 1.2
  python3 emsctl.py device WR1 offgrid off
  python3 emsctl.py device WR1 offgrid eco
  python3 emsctl.py device WR1 offgrid standard
  python3 emsctl.py device WR1 light off
  python3 emsctl.py device WR1 fan auto
  python3 emsctl.py device WR1 fan 2
  python3 emsctl.py device WR1 light unmanaged

Winter mode:
  python3 emsctl.py winter status
  python3 emsctl.py winter enable
  python3 emsctl.py winter disable

Dashboard authentication:
  python3 emsctl.py dashboard auth-status
  python3 emsctl.py dashboard set-password
  python3 emsctl.py dashboard change-password
  python3 emsctl.py dashboard disable-auth

Diagnostics:
  python3 emsctl.py diagnose
  python3 emsctl.py diagnose --deep
  python3 emsctl.py diagnose --hardware
  python3 emsctl.py diagnose --control
  python3 emsctl.py diagnose --control --sample-seconds 30
  python3 emsctl.py diagnose --control-quality --sample-seconds 60
  python3 emsctl.py diagnose --quality --json
  python3 emsctl.py diagnose --json
  python3 emsctl.py diagnose --support-bundle
  python3 emsctl.py diagnose --support-bundle --output /tmp/ems-support.zip

Backup / restore (config may contain secrets; database/InfluxDB hold history):
  python3 emsctl.py backup
  python3 emsctl.py backup create
  python3 emsctl.py backup create --type databases
  python3 emsctl.py backup create --compression-level 3
  python3 emsctl.py backup inspect data/backups/ems-config-manual-....tar.gz
  python3 emsctl.py backup restore data/backups/ems-config-manual-....tar.gz
  python3 emsctl.py backup restore data/backups/ems-databases-manual-....tar.gz
  python3 emsctl.py backup restore data/backups/...tar.gz --on-conflict keep --no-rollback
  python3 emsctl.py backup diff data/backups/...tar.gz --file config.json

Docker diagnostics:
  docker compose exec ems python3 emsctl.py diagnose
  docker compose exec ems python3 emsctl.py diagnose --control
  docker compose exec ems python3 emsctl.py diagnose --control-quality --sample-seconds 60
  docker compose exec ems python3 emsctl.py diagnose --support-bundle

Explicit config/runtime paths:
  python3 emsctl.py --config /etc/ems/config.json status
  python3 emsctl.py --runtime-state /var/lib/ems/runtime-state.json status
  python3 emsctl.py --config config.json --runtime-state runtime-state.json device WR1 max-power 600
  python3 emsctl.py --dashboard-auth config/dashboard-auth.json dashboard auth-status

Shell completion:
  source <(python3 emsctl.py completion bash)
  source <(python3 emsctl.py completion zsh)
"""


class EMSHelpFormatter(argparse.RawDescriptionHelpFormatter):
    pass


def fail(message, code=1):
    print(f"ERROR: {message}", file=sys.stderr)
    return code


def build_parser():
    parser = argparse.ArgumentParser(
        description="EMS runtime control CLI",
        epilog=TOP_LEVEL_EPILOG,
        formatter_class=EMSHelpFormatter,
    )
    parser.add_argument(
        "--config",
        help=(
            "Path to config.json. Default: EMS_CONFIG_FILE, else config/config.json "
            "(a config.json at the install root is read where it is until the next "
            "EMS start moves it there)."
        )
    )
    parser.add_argument(
        "--runtime-state",
        help="Path to runtime-state.json. Overrides config runtime_state_path."
    )
    parser.add_argument(
        "--dashboard-auth",
        help="Path to dashboard-auth.json. Overrides dashboard auth_file config."
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser(
        "status",
        help="Print current runtime state.",
        description="Print the current runtime-state.json payload.",
        epilog="""\
Examples:
  python3 emsctl.py status
  python3 emsctl.py --config config.json status
""",
        formatter_class=EMSHelpFormatter,
    )

    settings = subparsers.add_parser(
        "settings",
        help="List every operating value with its value, range and default.",
        description=(
            "List every operating value the runtime state holds, by the name get and set take: "
            "its current value, what set accepts and the shipped default. Installation values "
            "live in config.json; get reads one."
        ),
        epilog="""\
Examples:
  python3 emsctl.py settings
  python3 emsctl.py settings winter
  python3 emsctl.py settings system.output_control
  python3 emsctl.py settings devices.WR1 --json
""",
        formatter_class=EMSHelpFormatter,
    )
    settings.add_argument(
        "prefix",
        nargs="?",
        default="",
        help="Only the values whose name starts with it, such as winter or devices.WR1.",
    )
    settings.add_argument("--json", action="store_true", help="Print machine-readable JSON.")

    get_setting = subparsers.add_parser(
        "get",
        help="Show one setting and the file that holds it.",
        description=(
            "Show one setting by name, from whichever file holds it: an operating value from "
            "runtime-state.json, an installation value from config.json. Secrets are redacted."
        ),
        epilog="""\
Examples:
  python3 emsctl.py get system.deadband
  python3 emsctl.py get devices.WR1.max_power
  python3 emsctl.py get grid_meter.ip
""",
        formatter_class=EMSHelpFormatter,
    )
    get_setting.add_argument("name", help="Setting name, such as winter.months or grid_meter.ip.")
    get_setting.add_argument("--json", action="store_true", help="Print machine-readable JSON.")

    set_setting = subparsers.add_parser(
        "set",
        help="Change one operating value by name; taken at the next cycle.",
        description=(
            "Change one operating value by name through the same checks as the dashboard and the "
            "Admin console; the running EMS takes it at its next cycle. An installation value is "
            "refused with the place in config.json that holds it, since it takes effect only at "
            "the next start."
        ),
        epilog="""\
Values:
  on/off for a switch, a number, months as 11,12,1,2, a time as HH:MM,
  max for a device's AC charge power, unmanaged for a device setting.

Examples:
  python3 emsctl.py set system.output_control.ramp_up_w_per_cycle 400
  python3 emsctl.py set winter.months 11,12,1,2
  python3 emsctl.py set devices.WR1.ac_charge_enabled off
""",
        formatter_class=EMSHelpFormatter,
    )
    set_setting.add_argument("name", help="Setting name, such as system.deadband.")
    set_setting.add_argument("value", help="The new value.")

    system = subparsers.add_parser(
        "system",
        help="Edit system runtime state.",
        description="Edit global EMS runtime values.",
        epilog="""\
Actions:
  enable             Enable EMS runtime control
  disable            Disable EMS runtime control
  max-power VALUE    Set max_total_power in watts
  loop-interval SEC  Set loop_interval in seconds
  min-output-limit W Set min_output_limit in watts
  grid-target-discharge W
                     Set grid_target_discharge_w, the meter reading while
                     discharging: -200 to 200 W, import positive, export negative
  grid-target-charge W
                     Set grid_target_charge_w, the meter reading while
                     charging: -200 to 200 W, import positive, export negative

Examples:
  python3 emsctl.py system disable
  python3 emsctl.py system max-power 1200
  python3 emsctl.py system loop-interval 5
""",
        formatter_class=EMSHelpFormatter,
    )
    system.add_argument(
        "action",
        choices=SYSTEM_ACTIONS,
        metavar="action",
        help="One of: " + ", ".join(SYSTEM_ACTIONS),
    )
    system.add_argument("value", nargs="?", help="Required for numeric actions.")

    device = subparsers.add_parser(
        "device",
        help="Edit device runtime state.",
        description="Edit per-device runtime values. Device names come from config.json.",
        epilog="""\
Actions:
  enable                         Enable a device
  disable                        Disable a device
  max-power VALUE                Set device max_power in watts
  offgrid off|eco|standard       Set offgrid socket mode
  pv-priority-factor VALUE       Set PV-first allocation weight
  ac-mode [output|input]         Set or show runtime AC mode role
  ac-charge on|off               Let the device charge from surplus, or not
  ac-discharge on|off            Let the device supply the house, or not; off
                                 ends a running discharge, charging stays allowed
  ac-charge-power WATTS|max      Set runtime AC charge inputLimit in watts;
                                 max (the default) charges at the device's maximum
  light on|off|unmanaged         Keep the inverter's light on or off
  fan auto|1|2|off|unmanaged     Keep the inverter's fan on auto, a speed, or off
  buzzer on|off|unmanaged        Keep the beeper on or off, where the inverter has one
  auto-heat on|off|unmanaged     Keep battery heating on or off, where the inverter has it

  unmanaged hands a setting back to the device and the Zendure app.

Examples:
  python3 emsctl.py device WR1 disable
  python3 emsctl.py device WR1 max-power 600
  python3 emsctl.py device WR1 ac-mode output
  python3 emsctl.py device WR1 ac-charge-power 200
  python3 emsctl.py device WR1 ac-mode input
  python3 emsctl.py device WR1 ac-discharge off
  python3 emsctl.py device WR1 offgrid eco
  python3 emsctl.py device WR1 pv-priority-factor 1.2
  python3 emsctl.py device WR1 light off
  python3 emsctl.py device WR1 fan auto
""",
        formatter_class=EMSHelpFormatter,
    )
    device.add_argument("name", help="Configured device name, for example WR1.")
    device.add_argument(
        "action",
        choices=DEVICE_ACTIONS,
        metavar="action",
        help="One of: " + ", ".join(DEVICE_ACTIONS),
    )
    device.add_argument("value", nargs="?", help="Required for max-power, offgrid, pv-priority-factor, ac-mode writes, ac-charge-power and the device settings.")

    ac_charge = subparsers.add_parser(
        "ac-charge",
        help="Edit AC charging runtime state.",
        description=(
            "Enable, disable, or inspect AC charging from surplus. Disabling it "
            "stops the EMS drawing from the grid without a restart."
        ),
        epilog="""\
Examples:
  python3 emsctl.py ac-charge status
  python3 emsctl.py ac-charge disable
  python3 emsctl.py device WR1 ac-charge off
""",
        formatter_class=EMSHelpFormatter,
    )
    ac_charge.add_argument(
        "action",
        choices=["enable", "disable", "status"],
        help="One of: enable, disable, status.",
    )
    ac_charge.add_argument("value", nargs="?", help=argparse.SUPPRESS)

    full_charge_assist = subparsers.add_parser(
        "full-charge-assist",
        help="Edit full-charge assist runtime state.",
        description=(
            "Enable, disable, or inspect the full-charge assist. A change "
            "applies in the next cycle, without a restart; its plan is set "
            "in the Admin console."
        ),
        epilog="""\
Examples:
  python3 emsctl.py full-charge-assist status
  python3 emsctl.py full-charge-assist disable
""",
        formatter_class=EMSHelpFormatter,
    )
    full_charge_assist.add_argument(
        "action",
        choices=["enable", "disable", "status"],
        help="One of: enable, disable, status.",
    )
    full_charge_assist.add_argument("value", nargs="?", help=argparse.SUPPRESS)

    schedule_cli.add_schedule_parser(subparsers, EMSHelpFormatter)
    forecast_cli.add_forecast_parser(subparsers, EMSHelpFormatter)

    winter = subparsers.add_parser(
        "winter",
        help="Edit winter runtime state.",
        description="Enable, disable, or inspect winter runtime mode.",
        epilog="""\
Examples:
  python3 emsctl.py winter status
  python3 emsctl.py winter enable
  python3 emsctl.py winter disable
""",
        formatter_class=EMSHelpFormatter,
    )
    winter.add_argument("action", choices=["enable", "disable", "status"], help="One of: enable, disable, status.")
    winter.add_argument("value", nargs="?", help=argparse.SUPPRESS)

    battery_care = subparsers.add_parser(
        "battery-care",
        help="Edit battery care runtime state.",
        description=(
            "Enable, disable, tune or inspect battery care: close to its minSoc a "
            "device keeps its PV, its battery adds a small margin above it, and "
            "further up a share that grows with the square of the distance until "
            "the full point."
        ),
        epilog="""\
Actions:
  enable, disable, status
  summer-full N    Points above minSoc for full power outside winter mode (0 = off)
  winter-full N    Points above minSoc for full power while winter mode is in effect (0 = off)
  pv-only N        Points above minSoc up to which a battery adds only the PV margin
  min-discharge W  Watts a battery may discharge one point above PV only
  pv-margin P      Percent of its PV a battery close to minSoc may add on top of it
  pv-margin-min W  Watts that margin is at least, never more than the PV itself

Examples:
  python3 emsctl.py battery-care status
  python3 emsctl.py battery-care winter-full 4
  python3 emsctl.py battery-care disable
""",
        formatter_class=EMSHelpFormatter,
    )
    battery_care.add_argument(
        "action",
        choices=list(runtime_commands.SECTION_COMMAND_TABLES["battery_care"]) + ["status"],
        help=(
            "One of: enable, disable, summer-full, winter-full, pv-only, min-discharge, "
            "pv-margin, pv-margin-min, status."
        ),
    )
    battery_care.add_argument(
        "value",
        nargs="?",
        help="Required for summer-full, winter-full, pv-only, min-discharge, pv-margin and pv-margin-min.",
    )

    frost = subparsers.add_parser(
        "frost-recorder",
        help="Switch the frost recorder on or off.",
        description=(
            "Switch the frost recorder on or off: while a battery is cold it records what the device "
            "reports and every write the EMS sends it, for a support bundle. On by default, in RAM; "
            "its place is storage.frost_trace_location in config.json (the Admin console's Storage "
            "settings), and status names the file it writes to."
        ),
        epilog="""\
Actions:
  enable, disable, status

Examples:
  python3 emsctl.py frost-recorder enable
  python3 emsctl.py frost-recorder status
""",
        formatter_class=EMSHelpFormatter,
    )
    frost.add_argument(
        "action",
        choices=list(runtime_commands.SECTION_COMMAND_TABLES["diagnostics"]) + ["status"],
        help="One of: enable, disable, status.",
    )
    frost.add_argument("value", nargs="?", help=argparse.SUPPRESS)

    dashboard = subparsers.add_parser(
        "dashboard",
        help="Manage dashboard authentication.",
        description="Manage local dashboard write-mode authentication.",
        epilog="""\
Examples:
  python3 emsctl.py dashboard auth-status
  python3 emsctl.py dashboard set-password
  python3 emsctl.py dashboard change-password
  python3 emsctl.py dashboard disable-auth

Password prompts do not echo input. Hidden automation flags are intentionally
omitted from normal help output.
""",
        formatter_class=EMSHelpFormatter,
    )
    dashboard_subparsers = dashboard.add_subparsers(
        dest="dashboard_command",
        required=True
    )

    set_password = dashboard_subparsers.add_parser(
        "set-password",
        help="Set dashboard admin password."
    )
    set_password.add_argument("--password", help=argparse.SUPPRESS)
    set_password.add_argument("--confirm-password", help=argparse.SUPPRESS)

    change_password = dashboard_subparsers.add_parser(
        "change-password",
        help="Change dashboard admin password."
    )
    change_password.add_argument("--current-password", help=argparse.SUPPRESS)
    change_password.add_argument("--new-password", help=argparse.SUPPRESS)
    change_password.add_argument("--confirm-password", help=argparse.SUPPRESS)

    disable_auth = dashboard_subparsers.add_parser(
        "disable-auth",
        help=(
            "Delete the shared Dashboard/Admin password file. The Admin Console "
            "then offers first-password setup to the next visitor."
        )
    )
    disable_auth.add_argument(
        "--yes",
        action="store_true",
        help="Do not ask for confirmation.",
    )
    dashboard_subparsers.add_parser(
        "auth-status",
        help="Show dashboard authentication status."
    )

    diagnose = subparsers.add_parser(
        "diagnose",
        help="Run read-only local diagnostics.",
        description=(
            "Run read-only diagnostics for config, runtime-state, data paths, "
            "and container mounts without contacting external services."
        ),
        epilog="""\
Examples:
  python3 emsctl.py diagnose
  python3 emsctl.py diagnose --json
  python3 emsctl.py diagnose --deep
  python3 emsctl.py diagnose --hardware
  python3 emsctl.py diagnose --control
  python3 emsctl.py diagnose --control --sample-seconds 30
  python3 emsctl.py diagnose --control-quality --sample-seconds 60
  python3 emsctl.py diagnose --quality --json
  python3 emsctl.py diagnose --support-bundle
  python3 emsctl.py diagnose --support-bundle --output /tmp/ems-support.zip
""",
        formatter_class=EMSHelpFormatter,
    )
    diagnose.add_argument(
        "--json",
        action="store_true",
        help="Print machine-readable diagnostic output.",
    )
    diagnose.add_argument(
        "--deep",
        action="store_true",
        help="Run deeper local read-only operational checks.",
    )
    diagnose.add_argument(
        "--hardware",
        action="store_true",
        help="Run optional short-timeout read-only hardware/network probes.",
    )
    diagnose.add_argument(
        "--support-bundle",
        action="store_true",
        help="Create a redacted ZIP support bundle.",
    )
    diagnose.add_argument(
        "--control",
        action="store_true",
        help="Explain current EMS control/regulation behavior from local state.",
    )
    diagnose.add_argument(
        "--control-quality",
        action="store_true",
        help="Evaluate zero-export, PV usage, and SOC balancing quality.",
    )
    diagnose.add_argument(
        "--quality",
        action="store_true",
        help="Alias for --control-quality.",
    )
    diagnose.add_argument(
        "--sample-seconds",
        type=int,
        default=0,
        help="Collect local runtime-state meter samples for control diagnostics.",
    )
    diagnose.add_argument(
        "--output",
        help="ZIP output path. Only valid with --support-bundle.",
    )

    grid_meter = subparsers.add_parser(
        "grid-meter",
        help="Probe the configured grid meter read endpoint.",
        description=(
            "Read-only grid-meter communication test. Repeatedly reads the "
            "configured grid meter and reports success rate and read latency."
        ),
        epilog="""\
Examples:
  python3 emsctl.py grid-meter test
  python3 emsctl.py grid-meter test --duration 120 --interval 1
""",
        formatter_class=EMSHelpFormatter,
    )
    grid_meter_subparsers = grid_meter.add_subparsers(
        dest="action",
        required=True,
    )
    grid_meter_test = grid_meter_subparsers.add_parser(
        "test",
        help="Repeatedly read the grid meter and report latency/error stats.",
        formatter_class=EMSHelpFormatter,
    )
    grid_meter_test.add_argument(
        "--duration",
        type=int,
        default=30,
        help="Total test duration in seconds (default: 30).",
    )
    grid_meter_test.add_argument(
        "--interval",
        type=float,
        default=1.0,
        help="Seconds between reads (default: 1.0).",
    )

    influx = subparsers.add_parser(
        "influx",
        help="Set up, inspect or reconcile the InfluxDB history backend.",
        description=(
            "Manage the optional InfluxDB 2.x history backend. Config is the "
            "source of truth: 'init' sets up the bundled docker-compose "
            "InfluxDB zero-config (generate local secrets, start it, sync "
            "schema); 'sync' reconciles buckets, retention and downsampling "
            "tasks to match config.json; 'status' reports the live buckets, "
            "tasks and task health; 'prune' deletes the downsampling tasks "
            "'sync' retired."
        ),
        epilog="""\
Examples:
  python3 emsctl.py influx init
  python3 emsctl.py influx init --no-start
  python3 emsctl.py influx init --no-sync --json
  python3 emsctl.py influx status
  python3 emsctl.py influx status --json
  python3 emsctl.py influx sync
  python3 emsctl.py influx sync --json
  python3 emsctl.py influx sync --safe
  python3 emsctl.py influx prune --dry-run
  python3 emsctl.py influx prune
""",
        formatter_class=EMSHelpFormatter,
    )
    influx.add_argument(
        "action",
        choices=("init", "status", "sync", "prune"),
        help=(
            "init: complete Analytics setup (bundled: secrets, start, wait, "
            "sync; external: validate, check connectivity, sync). "
            "status: read live schema. sync: reconcile schema to config. "
            "prune: delete the downsampling tasks sync disabled."
        ),
    )
    influx.add_argument(
        "--json",
        action="store_true",
        help="Print machine-readable output.",
    )
    influx.add_argument(
        "--no-start",
        action="store_true",
        help="init: create/merge secrets only; do not start the container.",
    )
    influx.add_argument(
        "--no-sync",
        action="store_true",
        help="init: skip the schema sync step after InfluxDB is ready.",
    )
    influx.add_argument(
        "--force-disabled",
        action="store_true",
        help="init: proceed even when influxdb.enabled is false in config.",
    )
    influx.add_argument(
        "--dry-run",
        action="store_true",
        help="prune: list what would be deleted without deleting anything.",
    )
    influx.add_argument(
        "--safe",
        action="store_true",
        help=(
            "sync: create what is missing, bring the EMS's own tasks' Flux up to "
            "date and delete nothing; leave a task switched off and any retention "
            "whose shortening would drop data as they are."
        ),
    )

    config_cmd = subparsers.add_parser(
        "config",
        help="Inspect, initialize, or upgrade config.json.",
        description=(
            "Inspect, initialize, or upgrade config.json. The init command "
            "guides first setup; upgrade fills missing persisted keys from "
            "config.template.json."
        ),
        epilog="""\
Examples:
  python3 emsctl.py config init
  python3 emsctl.py config init --dry-run
  python3 emsctl.py config upgrade --dry-run
  python3 emsctl.py config upgrade
  python3 emsctl.py config upgrade --yes --backup
  python3 emsctl.py config upgrade --yes --no-backup
""",
        formatter_class=EMSHelpFormatter,
    )
    config_subparsers = config_cmd.add_subparsers(
        dest="config_command",
        required=True,
    )
    config_init = config_subparsers.add_parser(
        "init",
        help="Run the guided first setup assistant.",
        description=(
            "Run a local guided setup assistant for beginner-relevant "
            "config.json values. Existing edited configs preserve unknown "
            "keys and unrelated values."
        ),
        formatter_class=EMSHelpFormatter,
    )
    config_init.add_argument(
        "--dry-run",
        action="store_true",
        help="Show the generated config preview without writing config.json.",
    )
    config_init.add_argument(
        "--yes",
        action="store_true",
        help="Run without prompts, accepting existing values and defaults.",
    )
    config_init.add_argument(
        "--analytics",
        action="store_true",
        help=(
            "Enable bundled InfluxDB analytics (Docker-first: secrets in "
            "config/influxdb.env)."
        ),
    )
    init_backup_policy = config_init.add_mutually_exclusive_group()
    init_backup_policy.add_argument(
        "--backup",
        dest="backup",
        action="store_true",
        default=None,
        help="Create a normal config backup before writing.",
    )
    init_backup_policy.add_argument(
        "--no-backup",
        dest="backup",
        action="store_false",
        help="Write without creating a backup.",
    )
    config_upgrade = config_subparsers.add_parser(
        "upgrade",
        help="Fill missing persisted config keys from config.template.json.",
        description=(
            "Plan or apply a template-based config.json upgrade. User values "
            "and unknown keys are preserved."
        ),
        formatter_class=EMSHelpFormatter,
    )
    config_upgrade.add_argument(
        "--dry-run",
        action="store_true",
        help="Show the upgrade plan without writing config.json.",
    )
    config_upgrade.add_argument(
        "--yes",
        action="store_true",
        help="Apply without interactive confirmation.",
    )
    backup_policy = config_upgrade.add_mutually_exclusive_group()
    backup_policy.add_argument(
        "--backup",
        dest="backup",
        action="store_true",
        default=None,
        help="Create a normal config backup before writing.",
    )
    backup_policy.add_argument(
        "--no-backup",
        dest="backup",
        action="store_false",
        help="Write without creating a backup.",
    )

    config_migrate_zendure = config_subparsers.add_parser(
        "migrate-zendure-mqtt",
        help="Plan or apply the safe Zendure MQTT control migration.",
        description=(
            "Resolve legacy Zendure MQTT control devices to a concrete, verified "
            "hardware model, or disable control where the model is unknown or "
            "conflicting. --dry-run shows the exact before/after diff without "
            "writing; without --yes an apply prompts for confirmation."
        ),
        formatter_class=EMSHelpFormatter,
    )
    config_migrate_zendure.add_argument(
        "--dry-run",
        action="store_true",
        help="Show the migration plan without writing config.json.",
    )
    config_migrate_zendure.add_argument(
        "--yes",
        action="store_true",
        help="Apply without interactive confirmation.",
    )
    config_migrate_zendure.add_argument(
        "--json",
        action="store_true",
        help="Emit the migration plan as machine-readable JSON.",
    )
    migrate_backup_policy = config_migrate_zendure.add_mutually_exclusive_group()
    migrate_backup_policy.add_argument(
        "--backup",
        dest="backup",
        action="store_true",
        default=None,
        help="Create a normal config backup before writing.",
    )
    migrate_backup_policy.add_argument(
        "--no-backup",
        dest="backup",
        action="store_false",
        help="Write without creating a backup.",
    )

    backup = subparsers.add_parser(
        "backup",
        help="Create, inspect or restore manual config backups.",
        description=(
            "Manual config backup/restore. A config backup is a tar.gz archive "
            "of config.json, the runtime state and configured dashboard "
            "auth/cert files (plus the bundled InfluxDB secret when bundled "
            "analytics is enabled). Config backups may contain secrets; "
            "optional password protection encrypts the whole archive into a "
            ".tar.gz.enc file. 'create --type databases' backs up the local "
            "SQLite databases (consistent SQLite snapshots). 'create --type "
            "influxdb' backs up bundled InfluxDB data via the official influx "
            "backup CLI (bundled mode only; external mode is rejected). Run "
            "'backup' with no action for an interactive menu."
        ),
        epilog="""\
Examples:
  python3 emsctl.py backup
  python3 emsctl.py backup create
  python3 emsctl.py backup create --type databases
  python3 emsctl.py backup create --type influxdb
  python3 emsctl.py backup create --output-dir ./my-backups
  python3 emsctl.py backup create --compression-level 3
  python3 emsctl.py backup inspect data/backups/ems-config-manual-2026-06-18-221500.tar.gz
  python3 emsctl.py backup restore data/backups/ems-config-manual-2026-06-18-221500.tar.gz
  python3 emsctl.py backup restore data/backups/ems-databases-manual-2026-06-18-221500.tar.gz
  python3 emsctl.py backup restore data/backups/ems-influxdb-manual-2026-06-18-221500.tar.gz
  python3 emsctl.py backup restore data/backups/...tar.gz --on-conflict keep --no-rollback
  python3 emsctl.py backup diff data/backups/...tar.gz --file config.json
""",
        formatter_class=EMSHelpFormatter,
    )
    backup.add_argument(
        "action",
        nargs="?",
        choices=BACKUP_ACTIONS,
        help=(
            "create: write a new config backup. restore: restore from a "
            "backup. inspect: print a backup manifest. diff: compare a backed "
            "up file to the current file. Omit for the interactive menu."
        ),
    )
    backup.add_argument(
        "file",
        nargs="?",
        help="Backup archive path (required for restore/inspect/diff).",
    )
    backup.add_argument(
        "--file",
        dest="diff_file",
        help="Config file to diff (used with 'backup diff').",
    )
    backup.add_argument(
        "--type",
        dest="type",
        choices=("config", "databases", "influxdb"),
        default="config",
        help=(
            "create: backup type — config (default), databases or influxdb "
            "(bundled InfluxDB data via the official influx backup CLI)."
        ),
    )
    backup.add_argument(
        "--compression-level",
        type=int,
        default=backup_mod.DEFAULT_COMPRESSION_LEVEL,
        help="gzip compression level 0-9 (default: 3). Used with 'create'.",
    )
    backup.add_argument(
        "--output-dir",
        default=None,
        help="create: directory for the created backup archive.",
    )
    backup.add_argument(
        "--password",
        action="store_true",
        help="create: prompt for a password and encrypt the backup.",
    )
    backup.add_argument(
        "--encryption",
        dest="encryption",
        choices=backup_mod.SUPPORTED_ENCRYPTION_ALGORITHMS,
        default=backup_mod.DEFAULT_ENCRYPTION_ALGORITHM,
        help=(
            "create: streaming AEAD algorithm for encrypted backups "
            f"(default: {backup_mod.DEFAULT_ENCRYPTION_ALGORITHM})."
        ),
    )
    backup.add_argument(
        "--chunk-size",
        dest="chunk_size",
        default=None,
        help="create: encryption chunk size, e.g. 4M or 1048576 (default: 4M).",
    )
    backup.add_argument(
        "--kdf-iterations",
        dest="kdf_iterations",
        type=int,
        default=None,
        help="create: PBKDF2-SHA256 iteration count (default: 300000).",
    )
    backup.add_argument(
        "--purpose",
        choices=("manual", "auto"),
        default="manual",
        help=(
            "create: what the backup is for -- manual (default), or auto for one "
            "a program makes, as an update does before it replaces the EMS; the "
            "Admin console's Cleanup counts auto backups and keeps the newest."
        ),
    )
    backup.add_argument(
        "--verify",
        dest="verify",
        action="store_true",
        help=(
            "create: after writing, open the archive and validate its manifest "
            "and every member checksum; exit non-zero if verification fails."
        ),
    )
    backup.add_argument(
        "--on-conflict",
        choices=("abort", "keep", "replace"),
        default=None,
        help="restore: how to handle existing differing files (default: ask).",
    )
    backup.add_argument(
        "--rollback",
        dest="rollback",
        action="store_true",
        default=None,
        help="restore: create a rollback backup before restoring.",
    )
    backup.add_argument(
        "--no-rollback",
        dest="rollback",
        action="store_false",
        help="restore: do not create a rollback backup before restoring.",
    )
    backup.add_argument(
        "--dry-run",
        action="store_true",
        help="restore: show what would change without writing files.",
    )

    subparsers.add_parser(
        "interactive",
        help="Open a menu for common runtime edits.",
        description="Open a dependency-free interactive menu for common runtime edits.",
        epilog="""\
Examples:
  python3 emsctl.py interactive
  python3 emsctl.py --config config.json interactive
""",
        formatter_class=EMSHelpFormatter,
    )
    subparsers.add_parser(
        "menu",
        help="Alias for interactive.",
        description="Alias for the interactive menu.",
        formatter_class=EMSHelpFormatter,
    )

    subparsers.add_parser(
        "examples",
        help="Print a longer command cookbook.",
        description="Print practical emsctl.py examples without reading or writing runtime-state.",
        formatter_class=EMSHelpFormatter,
    )

    completion = subparsers.add_parser(
        "completion",
        help="Generate optional shell completion.",
        description="Generate shell completion code. Completion is optional and dependency-free.",
        epilog="""\
Examples:
  python3 emsctl.py completion bash
  python3 emsctl.py completion zsh
""",
        formatter_class=EMSHelpFormatter,
    )
    completion.add_argument("shell", choices=COMPLETION_SHELLS, help="Shell completion format to print.")

    subparsers.add_parser(
        "help",
        help="Show top-level help.",
        description="Show the same top-level help as --help.",
        formatter_class=EMSHelpFormatter,
    )

    return parser


def parse_args(argv=None):
    return build_parser().parse_args(argv)


def root_config_moved_since_read(args):
    """Why emsctl must not write the root ``config.json`` it read, or None.

    An EMS start may move that file into ``config/`` while a command runs; a
    write to the old path then would leave the change beside the config the
    EMS reads.
    """

    if getattr(args, "config_waiting", False) and root_config_waiting(BASE_DIR) is None:
        return (
            f"{args.config} is no longer the config: config/config.json appeared while emsctl ran, as an EMS "
            "start moves it there; nothing was written. Run the command again."
        )
    return None


def load_config(path):
    if not path or not os.path.exists(path):
        return {}

    try:
        with open(path) as f:
            data = json.load(f)
    except Exception as exc:
        raise ValueError(f"cannot read config {path}: {exc}") from exc

    if not isinstance(data, dict):
        raise ValueError(f"config {path} must contain a JSON object")

    return data


ROOT_CONFIG_SILENT_COMMANDS = frozenset({"diagnose", "examples", "completion", "help"})


def resolve_config_path(args):
    """The config emsctl reads: ``--config``, ``EMS_CONFIG_FILE``, a root ``config.json`` still waiting, else ``config/config.json``.

    Only the EMS's start moves a root ``config.json`` into ``config/``; until
    then emsctl reads it where it is and says so on stderr, so a command never
    works on an empty config while the real one waits.
    """

    args.config_waiting = False
    if not args.config and not os.environ.get("EMS_CONFIG_FILE"):
        waiting = root_config_waiting(BASE_DIR)
        if waiting is not None:
            args.config_waiting = True
            if getattr(args, "command", None) not in ROOT_CONFIG_SILENT_COMMANDS:
                print(
                    f"config.json is still at the install root ({waiting}); emsctl reads it there until the "
                    "next EMS start moves it to config/config.json.",
                    file=sys.stderr,
                )
            return str(waiting)
    return str(resolve_ems_config_path(args.config, base_dir=BASE_DIR))


def print_diagnose_text(report):
    print(diagnose_text(report), end="")


def handle_diagnose_command(args):
    if args.output and not args.support_bundle:
        return fail("--output is only valid together with --support-bundle", code=2)
    if args.sample_seconds < 0:
        return fail("--sample-seconds must be >= 0", code=2)

    report = run_diagnosis(args)
    bundle_path = None
    if args.support_bundle:
        config_data, _ = diagnose_json_file(report["project"]["config_path"])
        bundle_path = diagnose_write_support_bundle(
            report,
            args,
            config_data if isinstance(config_data, dict) else {},
            report["project"]["runtime_state_path"],
        )
        report["support_bundle_path"] = bundle_path

    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print_diagnose_text(report)
        if bundle_path:
            print(f"Support bundle: {bundle_path}")
    return 1 if report["status"] == "error" else 0


def handle_grid_meter_command(args, config):
    if args.action != "test":
        return fail(f"unknown grid-meter action: {args.action}", code=2)

    import time as _time

    from ems.clients import (
        GRID_METER_READY_SECONDS,
        create_grid_meter_client,
        create_session,
        wait_for_grid_meter,
    )
    from ems.health import percentile

    import ems.config as cfg

    config, _rewritten = cfg.rewrite_retired_config_shapes(config)
    grid_meter = config.get("grid_meter")
    if not isinstance(grid_meter, dict):
        grid_meter = {}

    # Resolve a named broker profile (broker_ref) into an effective inline block
    # so the same code path works for legacy inline and broker_ref D0 configs.
    effective = dict(grid_meter)
    meter_type = str(grid_meter.get("type", "shelly")).strip().lower()
    if meter_type in cfg.MQTT_GRID_METER_TYPES:
        try:
            effective["mqtt"] = cfg.resolve_grid_meter_mqtt_settings(config)
        except ValueError as exc:
            return fail(f"cannot resolve grid meter broker: {exc}", code=2)

    try:
        try:
            runtime_data, _signature = RuntimeState.read_file(resolve_runtime_path(args, config))
        except (OSError, ValueError):
            runtime_data = {}
        system, _ac_charge_control = config_mod.control_tuning_sections(config, runtime_data)
        client = create_grid_meter_client(
            effective,
            create_session(),
            max_age_seconds=system["output_control"].get("telemetry_max_age_seconds"),
        )
    except Exception as exc:
        return fail(f"cannot create grid meter client: {exc}", code=2)

    provider = getattr(client, "provider", "grid meter")
    endpoint = (
        getattr(client, "endpoint", None)
        or getattr(client, "ip", None)
        or getattr(client, "url", "")
    )
    duration = max(1, int(args.duration))
    interval = max(0.0, float(args.interval))

    print(f"Grid meter read test: {provider} {endpoint}".rstrip())
    print(f"Duration: {duration}s")

    latencies = []
    reads = ok = failed = 0
    latest_power = None
    try:
        wait_for_grid_meter(client, min(duration, GRID_METER_READY_SECONDS))
        deadline = _time.monotonic() + duration
        while _time.monotonic() < deadline:
            prev_success = client.health.success_count
            latest_power = client.get_power()
            reads += 1
            if client.health.last_latency_ms is not None:
                latencies.append(client.health.last_latency_ms)
            if client.health.success_count > prev_success:
                ok += 1
            else:
                failed += 1
            if interval and _time.monotonic() < deadline:
                _time.sleep(interval)
    finally:
        close = getattr(client, "close", None)
        if callable(close):
            close()

    print(f"Reads: {reads}")
    print(f"OK: {ok}")
    print(f"Failed: {failed}")
    if ok and latest_power is not None:
        print(f"Latest power: {latest_power} W")
    elif (
        str(getattr(client, "transport", "")).lower() == "mqtt"
        or str(getattr(client, "provider", "")).lower() == "mqtt"
    ):
        print("Latest power: unavailable (no fresh MQTT value received)")
    elif str(getattr(client, "transport", "")).lower() == "modbus_tcp":
        print("Latest power: unavailable (no fresh Modbus value received)")
    if latencies:
        print(f"p50 latency: {int(round(percentile(latencies, 0.5)))} ms")
        print(f"p95 latency: {int(round(percentile(latencies, 0.95)))} ms")
        print(f"max latency: {int(round(max(latencies)))} ms")

    return 0 if failed == 0 else 1


def int_value(value, field, minimum=0):
    if value is None:
        raise ValueError(f"{field} requires a value")

    try:
        parsed = int(float(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be numeric") from exc

    if parsed < minimum:
        raise ValueError(f"{field} must be >= {minimum}")

    return parsed


def strict_int_value(value, field, minimum=0):
    if value is None:
        raise ValueError(f"{field} requires a value")

    text = str(value).strip()

    try:
        parsed = int(text, 10)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be an integer") from exc

    if parsed < minimum:
        raise ValueError(f"{field} must be >= {minimum}")

    return parsed


def float_value(value, field, minimum=0.0):
    if value is None:
        raise ValueError(f"{field} requires a value")

    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be numeric") from exc

    if not math.isfinite(parsed):
        raise ValueError(f"{field} must be finite")

    if parsed < minimum:
        raise ValueError(f"{field} must be >= {minimum}")

    return parsed


def config_device_defaults(config):
    """The runtime entries a new runtime state starts with, as the EMS start seeds them.

    The devices the EMS builds, then every other device that keeps an entry,
    switched off in the config among them (ems.runtime_devices.seed_unbuilt_devices).
    """

    from ems.config import (
        http_control_device_configs,
        mqtt_control_device_configs,
    )

    devices = {}
    max_device_power = config_section(config, "system").get("max_device_power", 800)

    device_list = config.get("devices", []) if isinstance(config, dict) else []
    if not isinstance(device_list, list):
        device_list = []

    controllable = (
        http_control_device_configs(device_list)
        + mqtt_control_device_configs(device_list)
    )

    for item in controllable:
        if not isinstance(item, dict):
            continue

        name = item.get("name")
        if not name:
            continue

        entry = {
            "enabled": True,
            "max_power": int_value(
                item.get("max_power", max_device_power),
                f"devices.{name}.max_power",
                minimum=0
            ),
            "offgrid_socket_mode": config_mod.offgrid_socket_mode_for(
                item.get("grid_off_mode")
            ),
            "pv_priority_factor": float_value(
                item.get("pv_priority_factor", 1.0),
                f"devices.{name}.pv_priority_factor",
                minimum=0.01
            ),
            "ac_charge_enabled": bool(item.get("ac_charge_enabled", True)),
            "ac_discharge_enabled": bool(item.get("ac_discharge_enabled", True)),
        }
        identity = device_serial(item)
        if identity:
            entry["identity"] = identity
        devices[name] = entry

    return seed_unbuilt_devices(devices, device_list, config_mod.safe_int(max_device_power, 800, minimum=0))


def config_device_names(config):
    names = []
    for item in config.get("devices", []):
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if name:
            names.append(str(name))
    return names


def safe_completion_words(words):
    safe_word = re.compile(r"^[A-Za-z0-9._@%+,/-]+$")
    return [str(word) for word in words if safe_word.fullmatch(str(word))]


def completion_word_list(words):
    return " ".join(safe_completion_words(words))


def command_completion_words(parser):
    """Each command's first words as its parser accepts them: its subcommands, or its first positional's choices."""

    commands = next(
        action for action in parser._actions if isinstance(action, argparse._SubParsersAction)
    )
    words = {}
    for name, command in commands.choices.items():
        positionals = [action for action in command._actions if not action.option_strings]
        if positionals and positionals[0].choices:
            words[name] = safe_completion_words(positionals[0].choices)
    return words


def device_value_words():
    """The words each device action takes as its value, where it takes one of a fixed set."""

    words = {}
    for action, command in runtime_commands.DEVICE_COMMANDS.items():
        if command.choices:
            words[action] = safe_completion_words(word for word, _ in command.choices)
            continue
        if command.value is not None:
            continue
        value_type, rule = runtime_commands.WRITABLE_DEVICE_FIELDS.get(command.key, (None, None))
        if value_type == "enum":
            words[action] = safe_completion_words(rule)
        elif value_type == "int_or_max":
            words[action] = safe_completion_words((runtime_commands.DEVICE_MAXIMUM,))
        elif value_type == "setting":
            words[action] = safe_completion_words((*rule, device_settings.UNMANAGED))
    return words


def completion_setting_words(config):
    """The words emsctl settings, get and set complete: groups, names and each value's fixed words.

    The operating values are named for the devices a fresh runtime state
    holds (config_device_defaults), the installation values for every device
    the config names.
    """

    try:
        devices = list(config_device_defaults(config))
    except ValueError:
        devices = []
    names = settings_cli.setting_names(devices)
    return {
        "groups": safe_completion_words(settings_cli.group_names(devices)),
        "set": safe_completion_words(names),
        "get": safe_completion_words(dict.fromkeys([*names, *settings_cli.installation_names(config)])),
        "values": [
            (safe_completion_words(value_names), safe_completion_words(words))
            for words, value_names in settings_cli.value_words(devices).items()
            if safe_completion_words(value_names)
        ],
    }


def completion_script_bash(config):
    value_options = "|".join(GLOBAL_VALUE_OPTIONS)
    setting_words = completion_setting_words(config)
    set_values = "".join(
        f"          {'|'.join(names)})\n"
        f'            COMPREPLY=( $(compgen -W "{" ".join(words)}" -- "$cur") )\n'
        "            ;;\n"
        for names, words in setting_words["values"]
    )
    commands = completion_word_list(TOP_LEVEL_COMMANDS)
    command_case = "|".join(safe_completion_words(TOP_LEVEL_COMMANDS))
    device_actions = completion_word_list(DEVICE_ACTIONS)
    devices = completion_word_list(config_device_names(config))
    device_values = "".join(
        f"          {action})\n"
        f'            COMPREPLY=( $(compgen -W "{" ".join(words)}" -- "$cur") )\n'
        "            ;;\n"
        for action, words in device_value_words().items()
    )
    command_arms = "".join(
        f"    {name})\n"
        "      if ((position == 1)); then\n"
        f'        COMPREPLY=( $(compgen -W "{" ".join(words)}" -- "$cur") )\n'
        "      fi\n"
        "      ;;\n"
        for name, words in command_completion_words(build_parser()).items()
    )

    return f"""\
# Bash completion for emsctl.py
# Current shell:
#   source <(python3 emsctl.py completion bash)
# Persistent user install:
#   python3 emsctl.py completion bash > ~/.local/share/bash-completion/completions/emsctl

_emsctl_py_completion()
{{
  local cur command command_index position i
  COMPREPLY=()
  cur="${{COMP_WORDS[COMP_CWORD]}}"

  local commands="{commands}"
  local device_actions="{device_actions}"
  local devices="{devices}"
  local setting_groups="{" ".join(setting_words["groups"])}"
  local setting_names="{" ".join(setting_words["set"])}"
  local readable_names="{" ".join(setting_words["get"])}"

  if [[ "$cur" == --* ]]; then
    COMPREPLY=( $(compgen -W "{" ".join(GLOBAL_VALUE_OPTIONS)} --help" -- "$cur") )
    return 0
  fi

  case "${{COMP_WORDS[COMP_CWORD-1]}}" in
    {value_options})
      compopt -o filenames 2>/dev/null
      mapfile -t COMPREPLY < <(compgen -f -- "$cur")
      return 0
      ;;
  esac

  command=""
  for ((i = 1; i < COMP_CWORD; i++)); do
    case "${{COMP_WORDS[i]}}" in
      {value_options})
        ((i++))
        ;;
      {command_case})
        command="${{COMP_WORDS[i]}}"
        command_index=$i
        break
        ;;
    esac
  done

  if [[ -z "$command" ]]; then
    COMPREPLY=( $(compgen -W "$commands {" ".join(GLOBAL_VALUE_OPTIONS)}" -- "$cur") )
    return 0
  fi
  position=$((COMP_CWORD - command_index))

  case "$command" in
    device)
      if ((position == 1)); then
        COMPREPLY=( $(compgen -W "$devices" -- "$cur") )
      elif ((position == 2)); then
        COMPREPLY=( $(compgen -W "$device_actions" -- "$cur") )
      elif ((position == 3)); then
        case "${{COMP_WORDS[command_index + 2]}}" in
{device_values}        esac
      fi
      ;;
    settings)
      if ((position == 1)); then
        COMPREPLY=( $(compgen -W "$setting_groups" -- "$cur") )
      fi
      ;;
    get)
      if ((position == 1)); then
        COMPREPLY=( $(compgen -W "$readable_names" -- "$cur") )
      fi
      ;;
    set)
      if ((position == 1)); then
        COMPREPLY=( $(compgen -W "$setting_names" -- "$cur") )
      elif ((position == 2)); then
        case "${{COMP_WORDS[command_index + 1]}}" in
{set_values}        esac
      fi
      ;;
{command_arms}  esac
}}

complete -F _emsctl_py_completion emsctl.py
complete -F _emsctl_py_completion emsctl
"""


def zsh_array(words):
    return " ".join(safe_completion_words(words))


def completion_script_zsh(config):
    value_options = "|".join(GLOBAL_VALUE_OPTIONS)
    setting_words = completion_setting_words(config)
    set_values = "".join(
        f"          {'|'.join(names)})\n"
        f"            _values 'value' {' '.join(words)}\n"
        "            ;;\n"
        for names, words in setting_words["values"]
    )
    commands = zsh_array(TOP_LEVEL_COMMANDS)
    command_case = "|".join(safe_completion_words(TOP_LEVEL_COMMANDS))
    device_actions = zsh_array(DEVICE_ACTIONS)
    devices = zsh_array(config_device_names(config))
    device_values = "".join(
        f"          {action})\n"
        f"            _values '{action}' {' '.join(words)}\n"
        "            ;;\n"
        for action, words in device_value_words().items()
    )
    command_arms = "".join(
        f"    {name})\n"
        "      if (( position == 1 )); then\n"
        f"        _values '{name} action' {' '.join(words)}\n"
        "      fi\n"
        "      ;;\n"
        for name, words in command_completion_words(build_parser()).items()
    )

    return f"""\
#compdef emsctl.py emsctl
# Zsh completion for emsctl.py
# Current shell:
#   source <(python3 emsctl.py completion zsh)

_emsctl_py()
{{
  local -a commands device_actions devices setting_groups setting_names readable_names
  local -i i command_index=0 position
  commands=({commands})
  device_actions=({device_actions})
  devices=({devices})
  setting_groups=({" ".join(setting_words["groups"])})
  setting_names=({" ".join(setting_words["set"])})
  readable_names=({" ".join(setting_words["get"])})

  case "${{words[CURRENT - 1]}}" in
    {value_options})
      _files
      return
      ;;
  esac

  for (( i = 2; i < CURRENT; i++ )); do
    case "${{words[i]}}" in
      {value_options})
        (( i++ ))
        ;;
      {command_case})
        command_index=$i
        break
        ;;
    esac
  done

  if (( command_index == 0 )); then
    _describe 'command' commands
    return
  fi
  position=$(( CURRENT - command_index ))

  case "${{words[command_index]}}" in
    device)
      if (( position == 1 )); then
        _describe 'device' devices
      elif (( position == 2 )); then
        _describe 'device action' device_actions
      elif (( position == 3 )); then
        case "${{words[command_index + 2]}}" in
{device_values}        esac
      fi
      ;;
    settings)
      if (( position == 1 )); then
        _describe 'setting group' setting_groups
      fi
      ;;
    get)
      if (( position == 1 )); then
        _describe 'setting' readable_names
      fi
      ;;
    set)
      if (( position == 1 )); then
        _describe 'setting' setting_names
      elif (( position == 2 )); then
        case "${{words[command_index + 1]}}" in
{set_values}        esac
      fi
      ;;
{command_arms}  esac
}}

if [[ "${{zsh_eval_context[-1]}}" == loadautofunc ]]; then
  _emsctl_py "$@"
else
  compdef _emsctl_py emsctl.py emsctl
fi
"""


def print_examples():
    print(EXAMPLES_TEXT.rstrip())


def print_quick_help():
    print(QUICK_HELP_TEXT.rstrip())


def config_section(config, name):
    """A config section as a dict; a missing or malformed one reads as empty."""

    section = config.get(name) if isinstance(config, dict) else None
    return section if isinstance(section, dict) else {}


def runtime_defaults(config, existing=None):
    existing = existing if isinstance(existing, dict) else {}
    system = config_section(config, "system")
    tuning_system, tuning_ac_charge_control = config_mod.control_tuning_seed(
        config_mod.control_tuning(system, config.get("ac_charge_control"), emit_warning=lambda _message: None)
    )

    devices = config_device_defaults(config)
    existing_devices = existing.get("devices", {})

    if not devices and isinstance(existing_devices, dict):
        for name, value in existing_devices.items():
            if isinstance(value, dict):
                devices[name] = {
                    "enabled": True,
                    "max_power": 800,
                    "offgrid_socket_mode": "off",
                    "pv_priority_factor": 1.0,
                    "ac_charge_enabled": True,
                    "ac_discharge_enabled": True,
                    **({"identity": value["identity"]} if isinstance(value.get("identity"), str) and value["identity"].strip() else {}),
                }

    return {
        "system": {
            "enabled": system.get("enabled", True),
            "max_total_power": int_value(
                system.get("max_total_power", 800),
                "system.max_total_power",
                minimum=0
            ),
            "loop_interval": int_value(
                system.get("loop_interval", 5),
                "system.loop_interval",
                minimum=1
            ),
            "min_output_limit": int_value(
                system.get("min_output_limit", config_mod.default_runtime_config()["system"]["min_output_limit"]),
                "system.min_output_limit",
                minimum=0
            ),
            "grid_target_discharge_w": config_mod.grid_target_w(system.get("grid_target_discharge_w", 0)),
            "grid_target_charge_w": config_mod.grid_target_w(system.get("grid_target_charge_w", 0)),
            **tuning_system,
        },
        "winter": {
            "enabled": config_mod.safe_bool(
                config_section(config, "winter").get("enabled"),
                config_mod.WINTER_DEFAULTS["enabled"],
            ),
            **config_mod.winter_operating_values(config_section(config, "winter")),
        },
        "diagnostics": config_mod.diagnostics_operating_values(config_section(config, "diagnostics")),
        "ac_charge_control": {
            "enabled": config_mod.normalize_ac_charge_control_config(
                config.get("ac_charge_control", {})
            )["enabled"],
            **tuning_ac_charge_control,
        },
        "battery_care": config_mod.normalize_battery_care_config(
            config.get("battery_care")
        ),
        "battery_full_charge_assist": config_mod.readable_full_charge_assist_config(
            config.get("battery_full_charge_assist")
        ),
        "forecast": config_mod.forecast_operating_values(
            config_mod.normalize_forecast_config(config.get("forecast"))
        ),
        "devices": devices
    }


def open_runtime_state(path, config):
    """The runtime state emsctl reads and edits, as the EMS's RuntimeState.

    Returns it with whether the file is still to be created. An unreadable file
    is refused rather than replaced by defaults, and a missing one is created
    from its last good copy where one is usable, as the EMS would; one whose
    copy cannot be used is refused too.
    """

    existing = None
    signature = None
    if not os.path.exists(path):
        existing = read_last_good_runtime_state(path)
        if existing is None and os.path.lexists(last_good_runtime_state_path(path)):
            raise ValueError(
                f"runtime state {path} is missing and its last good copy cannot be read; "
                "the EMS starts with control off from it, emsctl does not"
            )
        if existing is not None:
            runtime_state = RuntimeState(
                path,
                runtime_defaults(config, existing),
                config_mod.recorded_defaults_revision(config),
                refresh_defaults=False,
            )
            runtime_state.adopt(existing, None)
            return runtime_state, True
    if os.path.exists(path):
        try:
            existing, signature = RuntimeState.read_file(path)
        except Exception as exc:
            raise ValueError(f"cannot read runtime state {path}: {exc}") from exc
        if not isinstance(existing, dict):
            raise ValueError(f"runtime state {path} must contain a JSON object")

    runtime_state = RuntimeState(
        path,
        runtime_defaults(config, existing),
        config_mod.recorded_defaults_revision(config),
        refresh_defaults=False,
    )
    if existing is None:
        return runtime_state, True
    runtime_state.adopt(existing, signature)
    return runtime_state, False


def ensure_no_value(args):
    if args.value is not None:
        raise ValueError(f"{args.action} does not take a value")


def normalize_runtime_role(value):
    role = str(value or "ac_output").strip().lower()
    return DEVICE_AC_MODE_ROLE_ALIASES.get(role)


def runtime_role_ac_mode_summary(role):
    if role == "ac_input":
        return {
            "role": "ac_input",
            "command": "input",
            "desired_ac_mode": 1,
            "output_control_allowed": False,
            "description": (
                "AC input/charge runtime role; normal EMS output allocation "
                "is blocked"
            ),
        }

    return {
        "role": "ac_output",
        "command": "output",
        "desired_ac_mode": 2,
        "output_control_allowed": True,
        "description": (
            "AC output/home-output runtime role; normal EMS output allocation "
            "is allowed"
        ),
    }


def print_device_ac_mode_status(device_name, device):
    role = normalize_runtime_role(device.get("runtime_role"))
    if role is None:
        role = "ac_output"
    summary = runtime_role_ac_mode_summary(role)
    print(json.dumps({
        "device": device_name,
        "runtime_role": summary["role"],
        "command": summary["command"],
        "desired_ac_mode": summary["desired_ac_mode"],
        "output_control_allowed": summary["output_control_allowed"],
        "description": summary["description"],
    }, indent=2, sort_keys=True))


def runtime_limits(config):
    """Bounds every runtime writer shares, derived from the static config."""

    return runtime_commands.build_validation_context(config)


RUNTIME_COMMAND_SCOPES = runtime_commands.EMSCTL_SCOPES


def handle_schedule_command(args, config):
    """emsctl schedule: rules beside this installation's runtime state."""

    runtime_path = resolve_runtime_path(args, config)
    configured = config.get("devices", [])
    controlled = config_mod.http_control_device_configs(configured) + config_mod.mqtt_control_device_configs(configured)
    devices = config_mod.device_identities([item["name"] for item in controlled if item.get("name")], configured)
    reported = None
    live_dir = diagnose_live_dir(config, runtime_path)
    status_path = readable_live_file(
        resolve_control_status_path(runtime_path, live_dir).parent,
        os.path.dirname(os.path.abspath(runtime_path)),
        CONTROL_STATUS_FILENAME,
    )
    if status_path.exists():
        with contextlib.suppress(OSError, ValueError):
            reported = json.loads(status_path.read_text(encoding="utf-8"))
    known, zone = schedule_cli.zone_of_running_ems(reported)
    control_status = diagnose_live_snapshot(runtime_path, live_dir=live_dir)["data"] or None
    try:
        return schedule_cli.handle_schedule_command(
            args,
            store=ScheduleStore(resolve_schedules_path(runtime_path)),
            devices=devices,
            validation_context=runtime_limits(config),
            zone=zone if known else local_zone(),
            now=datetime.now(timezone.utc),
            control_status=control_status,
        )
    except schedule_cli.ScheduleCommandError as exc:
        raise ValueError(f"schedule {args.schedule_command}: {exc}") from exc


def handle_settings_command(args, config):
    """emsctl settings, get and set: every setting by its name (ems.settings_cli)."""

    runtime_path = resolve_runtime_path(args, config)
    runtime_state, _created = open_runtime_state(runtime_path, config)
    context = runtime_limits(config)
    data = runtime_state.snapshot()
    if args.command == "settings":
        rows = settings_cli.settings_rows(data, context, args.prefix, config)
        if args.json:
            print(json.dumps({
                "runtime_state_path": runtime_path,
                "config_path": args.config,
                "settings": [settings_cli_json(row) for row in rows],
            }, indent=2))
        else:
            print_settings(rows, runtime_path, args.config)
        return 0
    if args.command == "get":
        row = settings_cli.describe(args.name, data, config, context)
        where = runtime_path if row["kind"] == settings_cli.OPERATION else args.config
        if args.json:
            print(json.dumps({**settings_cli_json(row), "file": where}, indent=2))
            return 0
        print(f"{row['name']} = {row['shown']}")
        if row["kind"] == settings_cli.OPERATION:
            print(f"  operating value in {where}; a change takes effect at the running EMS's next cycle")
            print(f"  allowed {row['allowed']}, default {row['default_shown']}")
            if "limit" in row:
                print(f"  limit {row['limit']} from {args.config}, changed only there")
            if row.get("device_active") is False:
                print(f"  {DEVICE_SWITCHED_OFF_NOTE.format(config=args.config)}")
        else:
            print(f"  installation value in {where}; a change takes effect at the next EMS start")
            if row.get("held_under") and row.get("held_in_runtime"):
                print(f"  held under {row['held_under']} in the runtime state, where an earlier build kept it; the EMS uses it until config.json names one")
            elif row.get("held_under"):
                print(f"  held under {row['held_under']}, where an older release kept it; a config upgrade moves it")
            if row["default_shown"] != "-":
                print(f"  default {row['default_shown']}")
        return 0
    if args.name in settings_cli.CONFIG_SET_NAMES:
        moved = root_config_moved_since_read(args)
        if moved:
            return fail(moved, code=2)
    result = settings_cli.set_value(
        runtime_state, config, args.name, args.value, context, config_path=args.config
    )
    if result.get("installation"):
        print(f"{result['name']}: {result['before']} -> {result['after']} in {args.config}")
        print("An installation value: it takes effect at the next EMS start.")
        if result.get("outside_data"):
            print(
                "Note: this directory is outside data/, where the Admin console cannot read the live files, "
                "and under Docker it stays inside the EMS container.",
                file=sys.stderr,
            )
        return 0
    print(f"{result['name']}: {result['before']} -> {result['after']} in {runtime_path}")
    print("The running EMS takes it at its next cycle.")
    if result["dropped"]:
        print(
            "Note: this value does not last. A fresh setup's reset is pending, or this runtime state was "
            "written while config.json still held template placeholders, so the EMS builds it afresh from "
            "config.json at its next start (for a placeholder seed, its first start without them) and drops "
            "the value. Set it again after that start.",
            file=sys.stderr,
        )
    if not result["device_active"]:
        print(f"Note: {DEVICE_SWITCHED_OFF_NOTE.format(config=args.config)}", file=sys.stderr)
    return 0


DEVICE_SWITCHED_OFF_NOTE = (
    "{config} switches this device off (devices[].enabled): the EMS does not read, show or "
    "control it, whatever its runtime values say"
)


def settings_cli_json(row):
    return {key: value for key, value in row.items() if key not in ("shown", "default_shown")}


def print_settings(rows, runtime_path, config_path):
    print(f"Operating values in {runtime_path}; a change takes effect at the running EMS's next cycle.")
    print()
    headers = ("NAME", "VALUE", "ALLOWED", "DEFAULT")
    table = [(row["name"], row["shown"], row["allowed"], row["default_shown"]) for row in rows]
    widths = [max(len(str(line[column])) for line in (headers, *table)) for column in range(3)]
    for line in (headers, *table):
        print("  ".join(str(cell).ljust(width) for cell, width in zip(line[:3], widths)) + "  " + str(line[3]))
    switched_off = list(dict.fromkeys(row["device"] for row in rows if row.get("device_active") is False))
    if switched_off:
        print()
        print(f"{', '.join(switched_off)}: {DEVICE_SWITCHED_OFF_NOTE.format(config=config_path)}.")
    print()
    print(
        f"Installation values (meter, devices, connections, write gates, power limits, ports) live in "
        f"{config_path} and take effect at the next start: emsctl get <name> reads one."
    )


def run_runtime_command(runtime_state, config, command, action, value=None, device=None):
    """Run one runtime edit through the EMS's command path, as emsctl."""

    label = f"device {device} {action}" if command == "device" else f"{command} {action}"
    try:
        return runtime_commands.run_command(
            runtime_state,
            RUNTIME_COMMAND_SCOPES[command],
            action,
            value,
            device=device,
            validation_context=runtime_limits(config),
            source="emsctl",
        )
    except runtime_commands.RuntimeWriteError as exc:
        raise ValueError(f"{label}: {exc}") from exc


def print_status(path, state, device_settings=None, builtin_broker=None, frost_trace=None):
    payload = {
        "runtime_state_path": path,
        "state": state
    }
    if frost_trace is not None:
        payload["frost_trace"] = frost_trace
    if device_settings:
        payload["device_settings"] = device_settings
    if builtin_broker is not None:
        payload["builtin_mqtt_broker"] = builtin_broker
    print(json.dumps(payload, indent=2, sort_keys=True))


def live_device_settings(runtime_path, config=None):
    """Each device's settings as the running EMS last saw them, from its live snapshot."""

    live_dir = diagnose_live_dir(config, runtime_path)
    devices = (diagnose_live_snapshot(runtime_path, live_dir=live_dir)["data"] or {}).get("devices")
    if not isinstance(devices, dict):
        return {}
    return {
        name: entry["settings"]
        for name, entry in devices.items()
        if isinstance(entry, dict) and isinstance(entry.get("settings"), dict) and entry["settings"]
    }


def prompt_new_password(args, password_attr="password"):
    password = getattr(args, password_attr, None)
    confirmation = getattr(args, "confirm_password", None)

    if password is None:
        password = getpass.getpass("New dashboard password: ")
    if confirmation is None:
        confirmation = getpass.getpass("Confirm dashboard password: ")

    if not password:
        raise ValueError("dashboard password must not be empty")
    if password != confirmation:
        raise ValueError("dashboard password confirmation does not match")
    if len(password) < 8:
        print(
            "WARNING: dashboard password is shorter than 8 characters.",
            file=sys.stderr,
        )

    return password


def resolve_influx_token_with_secret_file(influx_config):
    """Resolve a token from config/env, falling back to the bundled secret file.

    Running the bundled InfluxDB on the host means the ``token_env`` variable is
    usually only present inside the secret file, not the host environment, so
    bundled mode reads it from there when config/env do not provide one.

    Thin wrapper over :func:`ems.influx_setup.runtime_influx_token` so the
    host-side CLI and the EMS/dashboard runtime resolve credentials identically.
    """
    from ems import influx_setup

    return influx_setup.runtime_influx_token(influx_config)


def run_docker_compose(command, cwd, dry_run=False, stdout_to_stderr=False):
    """Run a docker compose command on the host. Returns the exit code.

    Kept thin and side-effect-only so it is easy to mock in unit tests, which
    never execute Docker.

    ``stdout_to_stderr`` redirects the child's stdout (and stderr) to this
    process's stderr. Docker Compose prints progress/status lines like
    ``Container ems-influxdb Running`` to stdout; in ``--json`` mode those would
    corrupt the single JSON document we emit, so callers pass
    ``stdout_to_stderr=args.json`` to keep stdout a clean JSON channel while the
    human-readable Docker output is still shown (on stderr).
    """

    # Trace goes to stderr so stdout stays a clean single JSON object for
    # --json consumers (and piping into jq).
    print("+ " + " ".join(command), file=sys.stderr)
    if dry_run:
        return 0
    stdout_target = sys.stderr if stdout_to_stderr else None
    stderr_target = sys.stderr if stdout_to_stderr else None
    try:
        completed = subprocess.run(
            command, cwd=cwd, stdout=stdout_target, stderr=stderr_target
        )
    except FileNotFoundError:
        print(
            "ERROR: 'docker' not found. Install Docker (with the compose "
            "plugin) or start InfluxDB manually.",
            file=sys.stderr,
        )
        return 1
    return completed.returncode


def run_influx_cli(argv, env, *, json_output=False):
    """Run the official ``influx`` CLI directly (Docker-first container mode).

    The host/token live in ``env`` (never argv), so the trace below is safe to
    print. Raises :class:`BackupError` when the CLI is missing from the image.
    """
    print("+ " + " ".join(argv), file=sys.stderr)
    stream = sys.stderr if json_output else None
    try:
        completed = subprocess.run(argv, env=env, stdout=stream, stderr=stream)
    except FileNotFoundError:
        raise backup_mod.BackupError(
            "'influx' CLI not found in the EMS container; rebuild the image so "
            "bundled InfluxDB backups work"
        )
    return completed.returncode


def execute_influx_schema_op(
    influx_config, action, ready_timeout_s=None, request_timeout_s=None,
    dry_run=False, safe=False,
):
    """Run a schema 'sync'/'status'/'prune' op, no printing. Returns (code, result).

    ``result`` is a single dict — ``{"action", "ok", "url", "report"|"error"}`` —
    so callers (the standalone command and ``influx init``) embed the
    data in their own single JSON object instead of this function emitting a
    second JSON fragment to stdout.

    The URL is container-aware: on the host, bundled ops connect via
    ``host_url`` (the published port) because the Docker compose service name in
    ``influxdb.url`` does not resolve on the host; inside the EMS container
    (``EMS_IN_CONTAINER=1``) they use that service name. This lets the
    Docker-first flow run ``docker compose exec ems ... influx sync`` directly.

    ``ready_timeout_s`` is how long to wait for InfluxDB to answer. It defaults
    by action rather than by caller, for one reason: the caller that must be
    patient -- the Admin maintenance apply, which starts the container and syncs
    straight after -- reaches this as a ``emsctl.py influx sync`` subprocess and
    has no way to pass a parameter. So ``sync``, which only setup runs, waits
    out a container start; a status read keeps the diagnostic budget, because it
    also serves health probes where waiting is a hang.

    ``request_timeout_s`` is the separate question of how long each phase of each
    request may take once InfluxDB is answering. A sync creates buckets and Flux
    tasks and keeps the generous budget; a status read is lookups only, and it
    runs inside check sequences whose ceiling is the sum of them. The two are
    independent: a caller can fail fast on an unreachable URL and still let the
    work that follows take its time. Both are overridable.

    A sync or prune holds the schema lock the running EMS's own sync takes, so
    the two never write the schema at the same time; ``safe`` is the sync that
    creates what is missing and deletes nothing (``schema.sync``).
    """
    from ems.file_io import FileLockTimeout
    from ems.history import confirmed_retention, schema
    from ems.history.influx_client import HistoryInfluxClient, wait_for_influx_ready
    from ems.history.schema_keeper import schema_sync_lock
    from ems import influx_setup

    url = influx_setup.runtime_influx_url(influx_config)
    token = resolve_influx_token_with_secret_file(influx_config)
    if not token:
        return 2, {
            "action": action,
            "ok": False,
            "url": url,
            "error": (
                "no InfluxDB token: set influxdb.token, export the env var "
                f"named by influxdb.token_env ({influx_config['token_env']}), "
                "or run 'emsctl.py influx init' for the bundled backend"
            ),
        }

    if ready_timeout_s is None:
        # Only setup runs a sync, and it may have just started the container.
        # Prune is something an operator runs afterwards, so it keeps the
        # diagnostic budget: waiting out a start there would be a hang.
        ready_timeout_s = (
            influx_setup.INFLUX_READY_TIMEOUT_SECONDS
            if action == "sync"
            else influx_setup.INFLUX_PROBE_READY_TIMEOUT_SECONDS
        )

    if request_timeout_s is None:
        # Prune writes, like sync does, so it gets the same per-request budget.
        request_timeout_s = (
            influx_setup.INFLUX_SYNC_REQUEST_TIMEOUT_SECONDS
            if action in ("sync", "prune")
            else influx_setup.INFLUX_PROBE_REQUEST_TIMEOUT_SECONDS
        )

    # Passed as a scalar deliberately: requests applies it to connect and to
    # read separately, so it is the tolerance per phase. Halving it to cap the
    # sum would instead make every individual phase less tolerant, and a lookup
    # that takes three seconds on a loaded board is slow, not broken.
    client = HistoryInfluxClient(
        url, influx_config["org"], token, timeout=request_timeout_s
    )

    try:
        wait_for_influx_ready(client, timeout_s=ready_timeout_s)
    except TimeoutError as exc:
        return 1, {"action": action, "ok": False, "url": url, "error": str(exc)}

    writes = action in ("sync", "prune")
    try:
        lock = schema_sync_lock(influx_setup.SCHEMA_LOCK_WAIT_SECONDS) if writes else contextlib.nullcontext()
        with lock:
            if action == "sync":
                report = schema.sync(client, influx_config, safe=safe)
            elif action == "prune":
                report = schema.prune(client, influx_config, dry_run=dry_run)
            else:
                confirmed = confirmed_retention.for_settings(
                    confirmed_retention.confirmations(confirmed_retention.confirmed_path()),
                    influx_config,
                )
                report = schema.status(
                    client,
                    influx_config,
                    confirmed={name: entry.retention_seconds for name, entry in confirmed.items()},
                )
    except FileLockTimeout:
        return 1, {
            "action": action,
            "ok": False,
            "url": url,
            "error": (
                f"another analytics schema sync is still running; run 'influx {action}' "
                "again once it has finished"
            ),
        }
    except Exception as exc:  # network/HTTP errors surface as a clean failure
        return 1, {
            "action": action,
            "ok": False,
            "url": url,
            "error": f"influx {action} failed: {exc}",
        }

    return 0, {"action": action, "ok": True, "url": url, "report": report}


def run_influx_schema_command(
    influx_config, action, json_output, dry_run=False, safe=False, telemetry_expected=True
):
    """Standalone 'influx sync'/'status'/'prune' handler (owns its own output).

    ``telemetry_expected`` is false where the EMS starts no telemetry writer
    (simulation), so a status there does not report raw data as missing.
    """
    from ems import influx_setup

    code, result = execute_influx_schema_op(
        influx_config, action, dry_run=dry_run, safe=safe
    )
    if action == "status" and isinstance(result.get("report"), dict):
        result["report"]["telemetry_expected"] = bool(telemetry_expected)

    # Surface the local data directory for the bundled backend so operators know
    # where history is persisted on disk (and what to include in backups).
    bundled = influx_config.get("mode") == "bundled"
    if action == "status" and bundled:
        result["data_dir"] = influx_setup.DEFAULT_DATA_DIR

    if json_output:
        print(json.dumps(result, indent=2, sort_keys=True))
        return code

    if not result["ok"]:
        return fail(result["error"], code=code)

    if action == "sync":
        print_influx_sync(result["report"])
    elif action == "prune":
        print_influx_prune(result["report"])
    else:
        print_influx_status(result["report"])
        if bundled:
            print(f"  data directory: {influx_setup.DEFAULT_DATA_DIR}")
    return code


def describe_token_status(influx_config):
    """Redacted token provenance for JSON output (never the raw value)."""
    from ems.config import resolve_influx_token
    from ems import influx_setup

    if str(influx_config.get("token", "")).strip():
        source = "config"
    elif resolve_influx_token(influx_config):
        source = "token_env"
    elif (
        influx_config.get("mode") == "bundled"
        and influx_setup.read_secret_file_token(influx_config)
    ):
        source = "secret_file"
    else:
        source = None

    present = source is not None
    return {
        "source": source,
        "present": present,
        "redacted": "********" if present else None,
    }


def redact_influx_env_summary(summary):
    """Return an output-safe copy of a bundled InfluxDB secret summary."""

    from ems import influx_setup

    redacted = {}
    for key, value in summary.items():
        redacted[key] = "<redacted>" if key in influx_setup.SECRET_KEYS else value
    return redacted


def redact_influx_env_generated_keys(keys):
    return ["<redacted>" for _key in keys]


def public_influx_env_report(report):
    """Return only non-sensitive setup fields plus explicit redactions."""

    return {
        "relative_path": str(report["relative_path"]),
        "created": bool(report["created"]),
        "generated_keys": redact_influx_env_generated_keys(report["generated_keys"]),
        "summary": redact_influx_env_summary(report["summary"]),
    }


def handle_influx_command(args, config):
    from ems.config import resolve_influxdb_config

    influx_config = influx_config_for_forecast(args, config, resolve_influxdb_config(config))

    # Only prune reads it, and the other actions write. Accepting it there and
    # ignoring it would turn "show me first" into the real thing.
    if getattr(args, "dry_run", False) and args.action != "prune":
        return fail(
            f"--dry-run applies to 'influx prune' only, not '{args.action}'",
            code=2,
        )
    if getattr(args, "safe", False) and args.action != "sync":
        return fail(
            f"--safe applies to 'influx sync' only, not '{args.action}'",
            code=2,
        )

    if args.action == "init":
        return handle_influx_init(args, influx_config)

    if not influx_config["enabled"]:
        return fail(
            "influxdb is disabled in config (set influxdb.enabled = true)",
            code=2,
        )

    return run_influx_schema_command(
        influx_config, args.action, args.json,
        dry_run=bool(getattr(args, "dry_run", False)),
        safe=bool(getattr(args, "safe", False)),
        telemetry_expected=not config_simulates(config),
    )


def influx_config_for_forecast(args, config, influx_config):
    """``influx_config`` planning the forecast's buckets and task only while the installation's forecast is on.

    The switch the next EMS start reads (ems.config_init.forecast_switched_on),
    as its schema keeper does (ems.history.schema.with_forecast_schema); where
    it cannot be read, off, as the keeper reads it then.
    """

    from ems.config_init import forecast_switched_on
    from ems.history import schema

    try:
        on = forecast_switched_on(getattr(args, "config", None), config, resolve_runtime_path(args, config))
    except Exception:
        on = False
    return schema.with_forecast_schema(influx_config, on)


def config_simulates(config):
    """Whether the EMS runs this config in simulation, read the way it reads it.

    A value that is not a JSON boolean is not simulation for the EMS (it runs
    without hardware writes instead), so ``"false"`` must not read as true here.
    """
    from ems.config import (
        CONTROL_FLAG_BLOCKING_SIDE,
        control_flag_default,
        optional_json_bool,
    )

    system = config.get("system") if isinstance(config.get("system"), dict) else {}
    try:
        return bool(
            optional_json_bool(
                system.get("simulation_mode"),
                "simulation_mode",
                default=control_flag_default("simulation_mode"),
            )
        )
    except ValueError:
        return CONTROL_FLAG_BLOCKING_SIDE["simulation_mode"]


# Shown when 'influx init' runs against a disabled config. Matches the dashboard
# hint so the operator sees one consistent instruction everywhere.
INFLUX_DISABLED_MESSAGE = (
    "InfluxDB is disabled in config.json. "
    "Enable influxdb.enabled to use Analytics history."
)


def handle_influx_init(args, influx_config):
    """Complete end-to-end setup for the configured InfluxDB backend.

    This is the one command an operator runs to make Analytics history work:

    - **bundled** mode generates local secrets, starts the container, waits for
      readiness and (when ``auto_sync``) reconciles the schema;
    - **external** mode never touches Docker — it validates the connection
      settings, checks connectivity and reconciles the schema when ``auto_sync``;
    - **disabled** config exits with a clear, actionable message.
    """
    if not influx_config["enabled"]:
        return handle_influx_init_disabled(args, influx_config)

    if influx_config["mode"] == "bundled":
        return handle_influx_init_bundled(args, influx_config)

    return handle_influx_init_external(args, influx_config)


def _influx_init_fail(args, influx_config, message, code=2):
    """Emit an ``influx init`` failure as text (stderr) or a single JSON object.

    Keeping the JSON-mode error inside one object preserves the "exactly one
    JSON document on stdout" contract for ``influx init --json``.
    """
    if args.json:
        print(json.dumps(
            {
                "ok": False,
                "command": "influx init",
                "enabled": influx_config["enabled"],
                "mode": influx_config["mode"],
                "started": False,
                "ready": False,
                "synced": False,
                "errors": [message],
            },
            indent=2,
            sort_keys=True,
        ))
        return code
    return fail(message, code=code)


def handle_influx_init_disabled(args, influx_config):
    """Disabled InfluxDB: print a helpful message; do not start Docker or sync.

    The only meaningful action while disabled is the secret-file-only bootstrap
    (``--force-disabled --no-start``) so an operator can pre-stage bundled
    secrets before flipping ``influxdb.enabled`` to true.
    """
    if args.force_disabled and influx_config["mode"] == "bundled":
        if not args.no_start:
            return _influx_init_fail(
                args,
                influx_config,
                "InfluxDB is disabled. Use --force-disabled --no-start to only "
                "create the secret file, or enable influxdb.enabled=true before "
                "starting bundled InfluxDB.",
            )
        # Secret-file-only path: reuse the bundled flow, which honours
        # --no-start and therefore never starts Docker or runs a sync.
        return handle_influx_init_bundled(args, influx_config)

    return _influx_init_fail(args, influx_config, INFLUX_DISABLED_MESSAGE)


def handle_influx_init_bundled(args, influx_config):
    """Bundled docker-compose InfluxDB: secrets -> start -> wait -> sync."""
    from ems import influx_setup
    from ems.paths import BASE_DIR

    # The bundled Compose overlays read a fixed env_file path, so a custom
    # secret_file would write secrets the container never sees. Refuse to start
    # in that case; --no-start (secret file only) is still allowed.
    if not args.no_start and not influx_setup.uses_default_secret_file(influx_config):
        return _influx_init_fail(
            args,
            influx_config,
            "influxdb.secret_file is not the default "
            f"'{influx_setup.DEFAULT_SECRET_FILE}'. The bundled Docker Compose "
            "overlays currently only read that path, so a custom secret_file "
            "would not reach the containers. Use --no-start to only write the "
            f"secret file, or set secret_file to '{influx_setup.DEFAULT_SECRET_FILE}'.",
        )

    # 1. Create/merge the local secret env file (idempotent, never overwrites).
    env_report = influx_setup.ensure_secret_file(influx_config)
    public_env_report = public_influx_env_report(env_report)

    # 2. Start bundled InfluxDB unless --no-start. Use the full compose file
    # set (base first) so env_file paths resolve against the repo root, but
    # bring up only the influxdb service.
    files = influx_setup.compose_files(influx_config)
    started = False
    if not args.no_start:
        # Pre-create the local bind-mount target so the container writes its DB
        # state under ./data/influxdb (idempotent).
        influx_setup.ensure_data_dir()
        command = influx_setup.build_compose_command(
            files, action=("up", "-d", "influxdb")
        )
        code = run_docker_compose(
            command, cwd=BASE_DIR, stdout_to_stderr=args.json
        )
        if code != 0:
            return _influx_init_fail(
                args,
                influx_config,
                "failed to start bundled InfluxDB via docker compose",
                code=1,
            )
        started = True

    # 3 + 4. Wait for readiness and reconcile the schema (when auto_sync). When
    # the schema is not synced we still run a readiness probe so 'ready' is
    # truthful and the operator gets a final status check. The nested op returns
    # its data so it stays inside this command's single JSON object.
    sync_ran = False
    ready = False
    sync_result = None
    errors = []
    do_sync = started and not args.no_sync and influx_config["auto_sync"]
    if do_sync:
        rc, sync_result = execute_influx_schema_op(influx_config, "sync")
        if rc == 0:
            sync_ran = True
            ready = True
        else:
            errors.append(sync_result["error"])
    elif started:
        # Final readiness check without changing the schema (auto_sync off or
        # --no-sync). A failed probe is not fatal: the container may still be
        # coming up and the operator is told to run 'influx sync' next.
        rc, _ = execute_influx_schema_op(
            influx_config,
            "status",
            ready_timeout_s=influx_setup.INFLUX_READY_TIMEOUT_SECONDS,
            request_timeout_s=influx_setup.INFLUX_SYNC_REQUEST_TIMEOUT_SECONDS,
        )
        ready = rc == 0

    ok = not errors
    payload = {
        "ok": ok,
        "command": "influx init",
        "enabled": influx_config["enabled"],
        "mode": influx_config["mode"],
        "secret_file": public_env_report["relative_path"],
        "secret_file_created": public_env_report["created"],
        "generated_keys": public_env_report["generated_keys"],
        "summary": public_env_report["summary"],
        "compose_files": files,
        "data_dir": influx_setup.DEFAULT_DATA_DIR,
        "started": started,
        "start_skipped": args.no_start,
        "ready": ready,
        "synced": sync_ran,
        "sync_skipped": not do_sync,
        "token": describe_token_status(influx_config),
        "errors": errors,
    }
    if sync_result is not None and sync_result.get("ok"):
        payload["sync_result"] = sync_result["report"]

    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0 if ok else 1

    if not ok:
        return fail(errors[0])

    print_influx_init(public_env_report, started, sync_ran, ready, args)
    return 0


def handle_influx_init_external(args, influx_config):
    """External InfluxDB: validate settings, check connectivity, sync if enabled.

    External InfluxDB is user-managed, so this never starts or stops Docker. It
    confirms the connection settings are present, verifies the server is
    reachable and (when ``auto_sync``) reconciles buckets/retention/tasks.
    """
    from ems import influx_setup

    token_status = describe_token_status(influx_config)
    missing = []
    if not influx_config["url"]:
        missing.append("influxdb.url")
    if not influx_config["org"]:
        missing.append("influxdb.org")
    if not influx_config["bucket_prefix"]:
        missing.append("influxdb.bucket_prefix")
    if not token_status["present"]:
        missing.append("influxdb.token or the influxdb.token_env env var")

    errors = []
    ready = False
    synced = False
    sync_result = None
    do_sync = not args.no_sync and influx_config["auto_sync"]

    if missing:
        errors.append(
            "external InfluxDB is not fully configured; set: " + ", ".join(missing)
        )
    else:
        # 'sync' reconciles the schema; 'status' is a connectivity check only.
        # Both wait for readiness first, so either confirms reachability. Both
        # get the diagnostic budget: external InfluxDB is user-managed and
        # nothing here started it, so a wrong URL is an error to report rather
        # than a container to sit out.
        action = "sync" if do_sync else "status"
        rc, result = execute_influx_schema_op(
            influx_config,
            action,
            ready_timeout_s=influx_setup.INFLUX_PROBE_READY_TIMEOUT_SECONDS,
        )
        if rc == 0:
            ready = True
            sync_result = result
            synced = do_sync
        else:
            errors.append(result["error"])

    ok = not errors
    payload = {
        "ok": ok,
        "command": "influx init",
        "enabled": influx_config["enabled"],
        "mode": "external",
        "user_managed": True,
        "url": influx_setup.host_cli_url(influx_config),
        "started": False,
        "start_skipped": True,
        "ready": ready,
        "synced": synced,
        "sync_skipped": not do_sync,
        "token": token_status,
        "errors": errors,
    }
    if do_sync and sync_result is not None and sync_result.get("ok"):
        payload["sync_result"] = sync_result["report"]

    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0 if ok else 1

    if not ok:
        return fail(errors[0])

    print_influx_init_external(influx_config, ready, synced, do_sync)
    return 0


def print_influx_init(env_report, started, sync_ran, ready, args):
    from ems import influx_setup

    print("InfluxDB bundled setup")
    verb = "created" if env_report["created"] else "updated"
    print(f"  secret file: {env_report['relative_path']} ({verb}, gitignored)")
    print(f"  data directory: {influx_setup.DEFAULT_DATA_DIR} (gitignored)")
    if env_report["generated_keys"]:
        print("  generated secrets: <redacted>")
    else:
        print("  generated secrets: none (existing values preserved)")
    print("  values:")
    for key, value in env_report["summary"].items():
        print(f"    {key}={value}")

    if started:
        print("  bundled InfluxDB: started (docker compose up -d influxdb)")
        print(f"  reachable: {'yes' if ready else 'not yet'}")
    else:
        print("  bundled InfluxDB: not started (--no-start)")

    if sync_ran:
        print("  schema sync: done")
    else:
        print("  schema sync: skipped")

    print("\nNext steps:")
    if not started:
        print("  - start InfluxDB:    python3 emsctl.py influx init")
    elif not sync_ran:
        print("  - reconcile schema:  python3 emsctl.py influx sync")
    print("  - check status:      python3 emsctl.py influx status")
    if started and sync_ran:
        print("\nAnalytics history is ready in the dashboard.")


def print_influx_init_external(influx_config, ready, synced, do_sync):
    print("InfluxDB external setup")
    print(f"  url: {influx_config['url']}")
    print(f"  reachable: {'yes' if ready else 'no'}")
    if synced:
        print("  schema sync: done")
    elif do_sync:
        print("  schema sync: skipped")
    else:
        print("  schema sync: skipped (auto_sync=false)")
    print(
        "\nExternal InfluxDB is user-managed: emsctl does not start or stop it."
    )
    print("Next steps:")
    if not synced:
        print("  - reconcile schema:  python3 emsctl.py influx sync")
    print("  - check status:      python3 emsctl.py influx status")


def print_influx_sync(report):
    print("InfluxDB schema sync")
    def days(seconds):
        return f"{seconds // 86400}d" if seconds else "infinite"

    for bucket in report["buckets"]:
        if bucket["action"] == "kept":
            why = (
                "could not check for older data"
                if bucket.get("reason") == "probe_failed"
                else "shortening it would delete older data"
            )
            print(
                f"  bucket {bucket['name']}: kept (retention "
                f"{days(bucket.get('live_retention_seconds', 0))}, config "
                f"{days(bucket['retention_seconds'])}: {why})"
            )
            continue
        print(
            f"  bucket {bucket['name']}: {bucket['action']} "
            f"(retention {days(bucket['retention_seconds'])})"
        )
    for task in report["tasks"]:
        print(f"  task {task['name']}: {task['action']}")
    for task in report["disabled_tasks"]:
        print(f"  task {task['name']}: {task['action']} ({task['reason']})")
    if not report["tasks"] and not report["disabled_tasks"]:
        print("  no downsampling tasks configured")


def print_influx_prune(report):
    print("InfluxDB downsampling task cleanup")
    tasks = report["tasks"]
    if not tasks:
        print("  nothing to remove")
        return
    for task in tasks:
        print(f"  task {task['name']}: {task['action']} ({task['reason']})")
    if any(task["action"] == "kept" for task in tasks):
        print("  a task still running is not removed; run 'influx sync' first")
    if any(task["action"] == "would_delete" for task in tasks):
        print("  dry run: nothing was removed")


def print_influx_status(report):
    print(f"InfluxDB schema status (prefix '{report['bucket_prefix']}')")
    print(f"  healthy: {'yes' if report['healthy'] else 'no'}")
    print("  buckets:")
    for bucket in report["buckets"]:
        if not bucket["exists"]:
            print(f"    {bucket['name']}: MISSING")
            continue
        retention = bucket["retention_seconds"] or 0
        retention_label = f"{retention // 86400}d" if retention else "infinite"
        print(f"    {bucket['name']}: ok (retention {retention_label})")
    print("  tasks:")
    if not report["tasks"]:
        print("    (none)")
    for task in report["tasks"]:
        print(
            f"    {task['name']}: status={task['status']} "
            f"last_run={task['last_run_status']} "
            f"latest_completed={task['latest_completed']}"
        )
    for name in report.get("missing_tasks", ()):
        print(f"    {name}: MISSING")
    if report.get("missing_buckets") or report.get("missing_tasks"):
        print("  run 'python3 emsctl.py influx sync --safe' to create what is missing")
    if report.get("raw_checked") and report.get("telemetry_expected", True):
        minutes = report["raw_window_seconds"] // 60
        if report.get("raw_latest"):
            print(f"  telemetry: newest point in {report['raw_bucket']} at {report['raw_latest']}")
        else:
            print(
                f"  telemetry: NONE in {report['raw_bucket']} for {minutes} minutes "
                "(the EMS log shows influx_writer_write_error if InfluxDB refuses the writes)"
            )


def confirm_disable_auth(args, auth_path):
    """Refuse to drop the shared password without an explicit yes."""

    if getattr(args, "yes", False):
        return
    print(
        f"This deletes {auth_path}, the one password for the Dashboard and the "
        "Admin Console. Until a new one is set, the Admin Console lets whoever "
        "opens it first choose the password."
    )
    if not sys.stdin.isatty():
        raise ValueError(
            "dashboard disable-auth needs confirmation; re-run with --yes"
        )
    answer = input("Type 'remove' to delete the password file: ")
    if answer.strip() != "remove":
        raise ValueError("cancelled; the password file was kept")


def handle_dashboard_command(args, config):
    auth_path = resolve_dashboard_auth_path(args, config)
    command = args.dashboard_command

    if command == "auth-status":
        configured = dashboard_auth.auth_configured(auth_path)
        if configured:
            print("Dashboard auth: configured")
            print("Dashboard write mode: available after login")
        else:
            print("Dashboard auth: not configured")
            print("Dashboard write mode: unavailable")
        return 0

    if command == "disable-auth":
        confirm_disable_auth(args, auth_path)
        dashboard_auth.remove_auth_file(auth_path)
        print("Dashboard auth: not configured")
        print("Dashboard write mode: unavailable")
        return 0

    if command == "set-password":
        password = prompt_new_password(args)
        dashboard_auth.write_password_file(auth_path, password)
        print(f"dashboard auth configured: {auth_path}")
        return 0

    if command == "change-password":
        if not dashboard_auth.auth_configured(auth_path):
            raise ValueError("dashboard auth is not configured")

        current_password = args.current_password
        if current_password is None:
            current_password = getpass.getpass("Current dashboard password: ")

        if not dashboard_auth.verify_password_file(auth_path, current_password):
            raise ValueError("current dashboard password is incorrect")

        password = prompt_new_password(args, password_attr="new_password")
        dashboard_auth.write_password_file(auth_path, password)
        print(f"dashboard auth updated: {auth_path}")
        return 0

    raise ValueError(f"unknown dashboard command {command}")


def make_args(**kwargs):
    return argparse.Namespace(**kwargs)


def prompt_text(label, default=None):
    suffix = f" [{default}]" if default is not None else ""
    try:
        value = input(f"{label}{suffix}: ").strip()
    except EOFError:
        return None
    if value == "" and default is not None:
        return str(default)
    return value


def prompt_choice(title, options):
    print()
    print(title)
    for index, (key, label) in enumerate(options, start=1):
        print(f"  {index}. {label} ({key})")

    keys = {key: key for key, _ in options}
    while True:
        raw = prompt_text("Choice")
        if raw is None:
            return "quit"
        value = raw.strip().lower().replace(" ", "-")
        if value in ("q", "quit", "exit"):
            return "quit"
        if value.isdigit():
            index = int(value)
            if 1 <= index <= len(options):
                return options[index - 1][0]
        if value in keys:
            return keys[value]
        print("ERROR: invalid choice; enter a number, command key, or quit.")


def prompt_device_name(state):
    devices = state.get("devices", {})
    if not isinstance(devices, dict) or not devices:
        print("ERROR: no configured devices found.")
        return None

    names = sorted(devices)
    print("Known devices: " + ", ".join(names))
    default = names[0] if len(names) == 1 else None
    name = prompt_text("Device", default=default)
    if name is None:
        return None
    if name not in devices:
        print(f"ERROR: unknown device {name}; known devices: {', '.join(names)}")
        return None
    return name


def run_interactive(args, config):
    runtime_path = resolve_runtime_path(args, config)
    open_runtime_state(runtime_path, config)

    menu_items = [
        ("status", "Show status"),
        ("system-enable", "System enable"),
        ("system-disable", "System disable"),
        ("system-max-power", "System max-power"),
        ("system-loop-interval", "System loop-interval"),
        ("system-min-output-limit", "System min-output-limit"),
        ("system-grid-target-discharge", "System grid-target-discharge"),
        ("system-grid-target-charge", "System grid-target-charge"),
        ("winter-status", "Winter status"),
        ("winter-enable", "Winter enable"),
        ("winter-disable", "Winter disable"),
        ("device-enable", "Device enable"),
        ("device-disable", "Device disable"),
        ("device-max-power", "Device max-power"),
        ("device-pv-priority-factor", "Device pv-priority-factor"),
        ("device-offgrid", "Device offgrid mode"),
        ("dashboard-auth-status", "Dashboard auth-status"),
        ("dashboard-set-password", "Dashboard set-password"),
        ("dashboard-change-password", "Dashboard change-password"),
        ("dashboard-disable-auth", "Dashboard disable-auth"),
        ("backup", "Backup / Restore"),
        ("quit", "Quit"),
    ]

    print("EMS Control CLI interactive mode")
    print("Safely edits runtime-state.json only.")
    print("Does not contact Zendure hardware.")

    while True:
        choice = prompt_choice("Select an action", menu_items)
        if choice == "quit":
            print("Bye.")
            return 0

        try:
            runtime_state, _ = open_runtime_state(runtime_path, config)
            state = runtime_state.snapshot()
            if choice == "status":
                print_status(runtime_path, state)
                continue

            if choice == "backup":
                run_backup_interactive(args, config)
                continue

            if choice.startswith("system-"):
                action = choice.removeprefix("system-")
                value = None
                if action in (
                    "max-power",
                    "loop-interval",
                    "min-output-limit",
                    "grid-target-discharge",
                    "grid-target-charge",
                ):
                    value = prompt_text(f"system {action}")
                    if value is None:
                        continue
                runtime_state, _ = open_runtime_state(runtime_path, config)
                run_runtime_command(runtime_state, config, "system", action, value)
                print(f"updated {runtime_path}")
                continue

            if choice == "winter-status":
                print_status(runtime_path, {"winter": state.get("winter", {})})
                continue

            if choice.startswith("winter-"):
                action = choice.removeprefix("winter-")
                runtime_state, _ = open_runtime_state(runtime_path, config)
                run_runtime_command(runtime_state, config, "winter", action)
                print(f"updated {runtime_path}")
                continue

            if choice.startswith("device-"):
                action = choice.removeprefix("device-")
                name = prompt_device_name(state)
                if name is None:
                    continue
                value = None
                if action in ("max-power", "pv-priority-factor"):
                    value = prompt_text(f"device {name} {action}")
                    if value is None:
                        continue
                elif action == "offgrid":
                    value = prompt_text("Offgrid mode (off, eco, standard)")
                    if value is None:
                        continue
                runtime_state, _ = open_runtime_state(runtime_path, config)
                run_runtime_command(runtime_state, config, "device", action, value, device=name)
                print(f"updated {runtime_path}")
                continue

            if choice.startswith("dashboard-"):
                dashboard_command = choice.removeprefix("dashboard-")
                handle_dashboard_command(
                    make_args(
                        dashboard_auth=args.dashboard_auth,
                        dashboard_command=dashboard_command,
                        password=None,
                        confirm_password=None,
                        current_password=None,
                        new_password=None,
                        yes=False,
                    ),
                    config,
                )
                continue

            print(f"ERROR: unsupported action {choice}")

        except (OSError, ValueError) as exc:
            print(f"ERROR: {exc}")


# ---------------------------------------------------------------------------
# Backup / restore
# ---------------------------------------------------------------------------

DIAGNOSE_HINT = "  python3 emsctl.py diagnose --deep"


def backup_path_kwargs(args, config):
    """Return the resolved path kwargs for backup file selection."""

    return {
        "base_dir": BASE_DIR,
        "config_path": args.config,
        "runtime_state_path": resolve_runtime_path(args, config),
        "dashboard_auth_path": resolve_dashboard_auth_path(args, config),
    }


def prompt_backup_password_new():
    """Prompt for a new backup password twice; return it or None on abort."""

    for _ in range(3):
        password = getpass.getpass("Enter backup password: ")
        if not password:
            print("ERROR: password must not be empty.")
            continue
        repeat = getpass.getpass("Repeat backup password: ")
        if password != repeat:
            print("ERROR: passwords do not match; try again.")
            continue
        return password
    print("ERROR: too many failed attempts; aborting.")
    return None


def print_sensitive_warning(included):
    sensitive = [entry["arcname"] for entry in included if entry["sensitive"]]
    print()
    print("Config backup may contain sensitive data:")
    for path in sensitive:
        print(f"  - {path}")
    if not sensitive:
        print("  (no files flagged sensitive)")


def print_backup_manifest(manifest):
    print(f"  type:       {manifest.get('backup_type')}")
    print(f"  purpose:    {manifest.get('backup_purpose')}")
    print(f"  created_at: {manifest.get('created_at')}")
    print(f"  format:     {manifest.get('backup_format')}")
    encryption = manifest.get("encryption", {})
    print(f"  encrypted:  {bool(encryption.get('enabled'))}")
    if manifest.get("rollback_for"):
        print(f"  rollback_for: {manifest['rollback_for']}")
    source = manifest.get("source", {})
    print(
        "  source:     "
        f"{source.get('git_commit_short')} ({source.get('git_branch')})"
    )
    print("  files:")
    for entry in manifest.get("files", []):
        if entry.get("sensitive"):
            flag = " [sensitive]"
        elif entry.get("privacy_relevant"):
            flag = " [privacy]"
        else:
            flag = ""
        print(
            f"    - {entry.get('path')} "
            f"({entry.get('size_bytes')} bytes){flag}"
        )
    skipped = manifest.get("skipped", [])
    if skipped:
        print("  skipped:")
        for entry in skipped:
            print(f"    - {entry.get('path')} ({entry.get('reason')})")

    databases = manifest.get("databases")
    if databases is not None:
        print("  databases:")
        for entry in databases:
            if entry.get("included"):
                state = "included"
            else:
                state = f"skipped ({entry.get('reason', 'missing')})"
            print(f"    - {entry.get('path')}  {state}")

    influx = manifest.get("influxdb")
    if influx is not None:
        print("  influxdb:")
        if "backup_method" in influx:
            # Dedicated bundled InfluxDB data backup.
            print(f"    included:      {bool(influx.get('included'))}")
            print(f"    mode:          {influx.get('mode')}")
            print(f"    service:       {influx.get('service')}")
            print(f"    backup_method: {influx.get('backup_method')}")
            print(f"    org:           {influx.get('org')}")
            print(f"    bucket_prefix: {influx.get('bucket_prefix')}")
        else:
            # InfluxDB status recorded in a database backup (data not included).
            print(f"    detected: {bool(influx.get('detected'))}")
            print(f"    mode:     {influx.get('mode')}")
            print(f"    included: {bool(influx.get('included'))}")
            print(f"    reason:   {influx.get('reason')}")


def resolve_create_password(args):
    """Resolve an optional new backup password before creating a backup.

    Returns ``(password_or_None, status)`` where ``status`` is ``"ok"``,
    ``"abort"`` (user aborted) or ``"error"`` (password entry failed).
    """

    if args.password:
        password = prompt_backup_password_new()
        return password, ("error" if password is None else "ok")
    if sys.stdin.isatty():
        choice = prompt_text(
            "Protect backup with password? [y/n/a]", default="n"
        )
        if choice is None or choice.lower().startswith("a"):
            return None, "abort"
        if choice.lower().startswith("y"):
            password = prompt_backup_password_new()
            return password, ("error" if password is None else "ok")
    return None, "ok"


def resolve_backup_create_options(args):
    """Validate compression/encryption options for a create command.

    Validated up front (before any password prompt) so invalid CLI options fail
    immediately with a clear message. Returns ``(options, error_code)`` where
    ``options`` is a dict with ``compression_level`` and ``encryption_options``;
    on invalid input ``options`` is ``None`` and ``error_code`` is non-zero. The
    encryption options are ignored by the create functions for an unencrypted
    backup.
    """

    level = getattr(args, "compression_level", backup_mod.DEFAULT_COMPRESSION_LEVEL)
    if not 0 <= level <= 9:
        return None, fail(f"invalid compression level: {level} (allowed 0-9)")

    try:
        chunk = backup_mod.parse_chunk_size(getattr(args, "chunk_size", None))
        encryption_options = backup_mod.build_encryption_options(
            algorithm=getattr(args, "encryption", None),
            chunk_size=chunk,
            kdf_iterations=getattr(args, "kdf_iterations", None),
        )
    except backup_mod.BackupError as exc:
        return None, fail(str(exc))

    return {"compression_level": level, "encryption_options": encryption_options}, None


def prompt_optional_rollback_password():
    """Ask whether to encrypt a rollback backup and collect its password.

    Returns ``(password_or_None, status)`` where ``status`` is ``"ok"`` or
    ``"abort"``.
    """

    print()
    print("Rollback backup may contain sensitive data.")
    choice = prompt_text(
        "Protect rollback backup with password? [y/n/a]", default="n"
    )
    if choice is None or choice.lower().startswith("a"):
        return None, "abort"
    if not choice.lower().startswith("y"):
        return None, "ok"

    password = getpass.getpass("Enter rollback backup password: ")
    repeat = getpass.getpass("Repeat rollback backup password: ")
    if not password or password != repeat:
        print("ERROR: passwords do not match; aborting rollback.")
        return None, "abort"
    return password, "ok"


def handle_backup_create(args, config):
    backup_type = getattr(args, "type", "config")
    if backup_type == "databases":
        return handle_backup_create_database(args, config)
    if backup_type == "influxdb":
        return handle_backup_create_influxdb(args, config)

    paths = backup_path_kwargs(args, config)
    included, skipped = backup_mod.collect_config_backup_files(config, **paths)
    if not included:
        return fail("no config files found to back up (config.json missing?)")

    options, error = resolve_backup_create_options(args)
    if options is None:
        return error

    print_sensitive_warning(included)

    password, status = resolve_create_password(args)
    if status == "error":
        return 1
    if status == "abort":
        print("Aborted.")
        return 0

    path = backup_mod.create_config_backup(
        config,
        backup_purpose=getattr(args, "purpose", None) or "manual",
        backup_dir=getattr(args, "output_dir", None),
        password=password,
        encryption_options=options["encryption_options"],
        compression_level=options["compression_level"],
        **paths,
    )
    print(f"Backup created:\n  {path}")
    return verify_created_backup(args, path, password)


def verify_created_backup(args, path, password):
    """Optionally verify a freshly-created archive (``backup create --verify``).

    Returns the CLI exit code: ``0`` when verification is off or passes,
    non-zero when the archive fails its manifest/checksum/decrypt validation so
    an orchestrator (Guided Upgrade) never treats an unverified backup as safe.
    """

    if not getattr(args, "verify", False):
        return 0
    try:
        summary = backup_mod.verify_backup(path, password=password)
    except backup_mod.BackupError as exc:
        return fail(f"backup verification failed: {exc}")
    print(f"Verified: {summary['files']} files")
    return 0


def print_influx_skip_notice(influx):
    if influx.get("detected"):
        print()
        print("InfluxDB analytics appears to be enabled.")
        print("InfluxDB data is not included in a database backup.")
        if influx.get("mode") == "bundled":
            print(
                "Back up bundled InfluxDB data separately with:"
            )
            print("  python3 emsctl.py backup create --type influxdb")
        else:
            print(
                "External InfluxDB is not covered by EMS backups; use your "
                "external InfluxDB backup strategy."
            )


def handle_backup_create_database(args, config):
    present, missing = backup_mod.collect_database_backup_files(
        config, base_dir=BASE_DIR
    )
    influx = backup_mod.detect_influxdb_status(config)

    print()
    print(
        "This backup may contain historical energy data and local runtime "
        "state."
    )
    print()
    if present:
        print("Databases to back up:")
        for entry in present:
            print(f"  - {entry['arcname']}")
    else:
        print("No SQLite databases found to back up.")
    for entry in missing:
        print(f"  - {entry['path']} (missing, skipped)")

    print_influx_skip_notice(influx)

    options, error = resolve_backup_create_options(args)
    if options is None:
        return error

    password, status = resolve_create_password(args)
    if status == "error":
        return 1
    if status == "abort":
        print("Aborted.")
        return 0

    path = backup_mod.create_database_backup(
        config,
        base_dir=BASE_DIR,
        backup_dir=getattr(args, "output_dir", None),
        backup_purpose=getattr(args, "purpose", None) or "manual",
        password=password,
        encryption_options=options["encryption_options"],
        compression_level=options["compression_level"],
    )
    print(f"Backup created:\n  {path}")
    return verify_created_backup(args, path, password)


# ---------------------------------------------------------------------------
# Bundled InfluxDB data backup / restore (Docker orchestration)
# ---------------------------------------------------------------------------

def _influx_normalized(config):
    from ems.config import resolve_influxdb_config

    return resolve_influxdb_config(config)


def _influx_compose_files(influx):
    from ems import influx_setup

    return influx_setup.compose_files(influx)


def _influx_require_token(influx):
    token = resolve_influx_token_with_secret_file(influx)
    if not token:
        raise backup_mod.BackupError(
            "no InfluxDB token resolved: set influxdb.token, export the env "
            f"var named by influxdb.token_env ({influx.get('token_env')}), or "
            "run 'python3 emsctl.py influx init' for the bundled backend"
        )
    return token


def _influx_ensure_running(files, *, json_output=False, create=True):
    """Start the bundled InfluxDB container (idempotent) before backup/restore.

    A backup passes ``create=False``: it only starts the container that ran
    on the data, never makes one from the image the compose file names now,
    so a pulled pin cannot convert the data before the backup has read it. A
    restore may create one (``--no-recreate`` keeps an existing one): what it
    restores replaces the data anyway.
    """
    from ems import influx_setup

    influx_setup.ensure_data_dir()
    if create:
        action = ("up", "-d", "--no-recreate", influx_setup.INFLUX_SERVICE)
    else:
        action = ("start", influx_setup.INFLUX_SERVICE)
    command = influx_setup.build_compose_command(files, action=action)
    if run_docker_compose(command, cwd=BASE_DIR, stdout_to_stderr=json_output) != 0:
        if not create:
            raise backup_mod.BackupError(
                "could not start the bundled InfluxDB container to back up from "
                "(there may be none). A backup never creates one: the image "
                "deploy/docker/compose.influxdb.yml names now may be newer than the "
                "one that wrote the data and would convert it one way. Name the image "
                "that wrote the data there (after a pull that moved the pin: the "
                "earlier one), run 'python3 emsctl.py influx init', back up again, "
                "then upgrade as docs/technical/influxdb.md describes"
            )
        raise backup_mod.BackupError(
            "failed to start bundled InfluxDB via docker compose"
        )


def _influx_container_url(influx):
    from ems import influx_setup

    url = influx_setup.runtime_influx_url(influx)
    if not url:
        raise backup_mod.BackupError(
            "could not resolve the bundled InfluxDB URL (set influxdb.url)"
        )
    return url


def make_influx_backup_runner(config, *, json_output=False):
    """Return a ``runner(dir)`` that fills it via the official ``influx backup``.

    Inside the EMS container the CLI runs directly against the bundled service;
    on a host it orchestrates the bundled container via ``docker compose``.
    """
    from ems import influx_setup

    influx = _influx_normalized(config)
    if influx_setup.is_container_runtime():
        return _make_influx_backup_runner_container(influx, json_output=json_output)
    return _make_influx_backup_runner_host(influx, json_output=json_output)


def _make_influx_backup_runner_container(influx, *, json_output=False):
    from ems import influx_setup

    url = _influx_container_url(influx)
    token = _influx_require_token(influx)

    def runner(host_influx_dir):
        argv = influx_setup.build_influx_cli_backup_argv(host_influx_dir)
        env = influx_setup.influx_cli_env(url, token)
        if run_influx_cli(argv, env, json_output=json_output) != 0:
            raise backup_mod.BackupError(
                "influx backup failed against the bundled InfluxDB"
            )

    return runner


def _make_influx_backup_runner_host(influx, *, json_output=False):
    from ems import influx_setup

    files = influx_setup.bundled_compose_files()
    _influx_require_token(influx)  # validate up front; secret stays in-container

    def runner(host_influx_dir):
        _influx_ensure_running(files, json_output=json_output, create=False)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        container_dir = f"/tmp/ems-influx-backup-{stamp}"
        backup_cmd = influx_setup.build_influx_backup_command(files, container_dir)
        if run_docker_compose(
            backup_cmd, cwd=BASE_DIR, stdout_to_stderr=json_output
        ) != 0:
            raise backup_mod.BackupError(
                "influx backup failed inside the bundled container"
            )
        copy_cmd = influx_setup.build_influx_copy_out_command(
            files, container_dir + "/.", host_influx_dir
        )
        if run_docker_compose(
            copy_cmd, cwd=BASE_DIR, stdout_to_stderr=json_output
        ) != 0:
            raise backup_mod.BackupError(
                "failed to copy the InfluxDB backup out of the container"
            )
        # Best-effort cleanup of the in-container temporary directory.
        cleanup_cmd = influx_setup.build_influx_exec_command(
            files, ("rm", "-rf", container_dir)
        )
        run_docker_compose(cleanup_cmd, cwd=BASE_DIR, stdout_to_stderr=json_output)

    return runner


def make_influx_restore_runner(config, *, json_output=False):
    """Return a ``runner(dir)`` that feeds ``dir`` to ``influx restore --full``.

    Inside the EMS container the CLI runs directly against the bundled service;
    on a host it orchestrates the bundled container via ``docker compose``.
    """
    from ems import influx_setup

    influx = _influx_normalized(config)
    if influx_setup.is_container_runtime():
        return _make_influx_restore_runner_container(influx, json_output=json_output)
    return _make_influx_restore_runner_host(influx, json_output=json_output)


def _make_influx_restore_runner_container(influx, *, json_output=False):
    from ems import influx_setup

    url = _influx_container_url(influx)
    token = _influx_require_token(influx)

    def runner(host_influx_dir):
        argv = influx_setup.build_influx_cli_restore_argv(host_influx_dir)
        env = influx_setup.influx_cli_env(url, token)
        if run_influx_cli(argv, env, json_output=json_output) != 0:
            raise backup_mod.BackupError(
                "influx restore --full failed against the bundled InfluxDB"
            )

    return runner


def _make_influx_restore_runner_host(influx, *, json_output=False):
    from ems import influx_setup

    files = _influx_compose_files(influx)
    _influx_require_token(influx)

    def runner(host_influx_dir):
        _influx_ensure_running(files, json_output=json_output)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        container_dir = f"/tmp/ems-influx-restore-{stamp}"
        mkdir_cmd = influx_setup.build_influx_exec_command(
            files, ("mkdir", "-p", container_dir)
        )
        if run_docker_compose(
            mkdir_cmd, cwd=BASE_DIR, stdout_to_stderr=json_output
        ) != 0:
            raise backup_mod.BackupError(
                "failed to create the restore directory inside the container"
            )
        copy_cmd = influx_setup.build_influx_copy_in_command(
            files, host_influx_dir + "/.", container_dir
        )
        if run_docker_compose(
            copy_cmd, cwd=BASE_DIR, stdout_to_stderr=json_output
        ) != 0:
            raise backup_mod.BackupError(
                "failed to copy the InfluxDB backup into the container"
            )
        restore_cmd = influx_setup.build_influx_restore_command(files, container_dir)
        if run_docker_compose(
            restore_cmd, cwd=BASE_DIR, stdout_to_stderr=json_output
        ) != 0:
            raise backup_mod.BackupError(
                "influx restore --full failed inside the bundled container"
            )
        cleanup_cmd = influx_setup.build_influx_exec_command(
            files, ("rm", "-rf", container_dir)
        )
        run_docker_compose(cleanup_cmd, cwd=BASE_DIR, stdout_to_stderr=json_output)

    return runner


def handle_backup_create_influxdb(args, config):
    evaluation = backup_mod.evaluate_influxdb_backup(config, base_dir=BASE_DIR)
    if not evaluation["supported"]:
        print()
        print(evaluation["message"])
        # disabled and stopped are no-ops (nothing to read); external is a hard reject.
        return 0 if evaluation["reason"] in ("disabled", "stopped") else 1

    print()
    print(
        "This backup may contain historical energy and runtime data and "
        "InfluxDB metadata."
    )

    options, error = resolve_backup_create_options(args)
    if options is None:
        return error

    password, status = resolve_create_password(args)
    if status == "error":
        return 1
    if status == "abort":
        print("Aborted.")
        return 0

    try:
        runner = make_influx_backup_runner(config)
        path = backup_mod.create_influxdb_backup(
            config,
            base_dir=BASE_DIR,
            backup_dir=getattr(args, "output_dir", None),
            backup_purpose=getattr(args, "purpose", None) or "manual",
            password=password,
            encryption_options=options["encryption_options"],
            compression_level=options["compression_level"],
            backup_runner=runner,
        )
    except backup_mod.BackupError as exc:
        return fail(str(exc))
    print(f"Backup created:\n  {path}")
    return verify_created_backup(args, path, password)


def print_influx_restore_done():
    print()
    print("InfluxDB restore completed.")
    print()
    print("Recommended next steps:")
    print("  python3 emsctl.py influx status")
    print(DIAGNOSE_HINT)


def handle_backup_restore_influxdb(
    args, config, archive_path, manifest, password, interactive
):
    evaluation = backup_mod.evaluate_influxdb_restore(config)
    if not evaluation["supported"]:
        print()
        print(evaluation["message"])
        return 1

    if args.dry_run:
        try:
            result = backup_mod.restore_influxdb_backup(
                archive_path, config, base_dir=BASE_DIR, password=password,
                dry_run=True,
            )
        except backup_mod.BackupPasswordError as exc:
            return fail(str(exc))
        except backup_mod.BackupError as exc:
            return fail(str(exc))
        print()
        for action in result["actions"]:
            print(f"  {action['action']}: {action['path']}")
        print("\nDry run: bundled InfluxDB data was not changed.")
        return 0

    print()
    print("InfluxDB restore can replace existing bundled analytics data.")

    interactive_tty = interactive and sys.stdin.isatty()

    # Rollback decision (default yes — destructive restore).
    do_rollback = args.rollback
    if do_rollback is None:
        if interactive_tty:
            choice = prompt_text(
                "Create rollback InfluxDB backup before restore? [y/n/a]",
                default="y",
            )
            if choice is None or choice.lower().startswith("a"):
                print("Aborted.")
                return 0
            do_rollback = choice.lower().startswith("y")
        else:
            do_rollback = False

    rollback_password = None
    if do_rollback and interactive_tty:
        rollback_password, status = prompt_optional_rollback_password()
        if status == "abort":
            print("Aborted.")
            return 0

    if do_rollback:
        try:
            runner = make_influx_backup_runner(config)
            rollback_path = backup_mod.create_influxdb_rollback_backup(
                config,
                os.path.basename(archive_path),
                base_dir=BASE_DIR,
                password=rollback_password,
                backup_runner=runner,
            )
        except backup_mod.BackupError as exc:
            return fail(f"rollback backup failed; restore not started: {exc}")
        print(f"Rollback backup created:\n  {rollback_path}")

    # Restore strategy confirmation. MVP supports replace only.
    if interactive_tty:
        choice = prompt_text(
            "Restore strategy: [r] replace existing bundled InfluxDB data / "
            "[a] abort",
            default="a",
        )
        if choice is None or not choice.strip().lower().startswith("r"):
            print("Aborted.")
            return 0
    elif args.on_conflict != "replace":
        return fail(
            "non-interactive InfluxDB restore requires --on-conflict replace "
            "to confirm the destructive replace strategy"
        )

    try:
        restore_runner = make_influx_restore_runner(config)
        backup_mod.restore_influxdb_backup(
            archive_path,
            config,
            base_dir=BASE_DIR,
            password=password,
            restore_runner=restore_runner,
        )
    except backup_mod.BackupPasswordError as exc:
        return fail(str(exc))
    except backup_mod.BackupError as exc:
        return fail(str(exc))

    print_influx_restore_done()
    return 0


def list_backup_files():
    backup_dir = backup_mod.default_backup_dir()
    if not os.path.isdir(backup_dir):
        return []
    names = [
        name for name in os.listdir(backup_dir)
        if name.startswith("ems-")
        and (name.endswith(".tar.gz") or name.endswith(".tar.gz.enc"))
    ]
    return [os.path.join(backup_dir, name) for name in sorted(names)]


def resolve_backup_password(args, archive_path, interactive):
    """Return a password for an (encrypted) archive, or None when not needed."""

    if not backup_mod.is_encrypted(archive_path):
        return None
    if interactive and sys.stdin.isatty():
        print("Backup is password protected.")
        return getpass.getpass("Enter backup password: ")
    if not sys.stdin.isatty():
        password = sys.stdin.readline().rstrip("\r\n")
        return password or None
    return None


def make_interactive_conflict_resolver(args, config, archive_path, password):
    def resolver(entry):
        while True:
            print()
            print(f"{entry['path']} already exists and differs.")
            choice = prompt_text("[k] keep / [r] replace / [d] diff / [a] abort")
            if choice is None:
                return "abort"
            choice = choice.strip().lower()
            if choice in ("k", "keep"):
                return "keep"
            if choice in ("r", "replace"):
                return "replace"
            if choice in ("a", "abort"):
                return "abort"
            if choice in ("d", "diff"):
                result = backup_mod.diff_backup_file(
                    archive_path,
                    entry["path"],
                    base_dir=BASE_DIR,
                    password=password,
                )
                if result["binary"]:
                    print(result["text"])
                else:
                    print(result["text"] or "(no differences in content)")
                continue
            print("ERROR: invalid choice.")

    return resolver


def print_restore_actions(actions):
    for action in actions:
        print(f"  {action['action']}: {action['path']}")
        if action.get("source_path"):
            print(
                f"    kept outside the project at {action['source_path']}; "
                "copy it back from the archive by hand if you need it"
            )


def print_restore_done(args, config, *, backup_type="config", influx=None, archive_path=None):
    print()
    if backup_type == "databases":
        print("Database restore completed.")
    else:
        print("Restore completed.")
    if archive_path:
        print(f"Restored from:\n  {os.path.abspath(archive_path)}")
    print()
    if backup_mod.running_in_container():
        print("Restart EMS so it reads the restored files, on the host:")
        print("  docker compose restart ems")
    else:
        print("Restart the EMS process so it reads the restored files.")
    if influx and influx.get("detected"):
        print()
        if influx.get("mode") == "bundled":
            print(
                "Note: InfluxDB data was not part of this backup and was not "
                "restored. Restore bundled InfluxDB data separately with "
                "'backup restore data/backups/ems-influxdb-...tar.gz'."
            )
        else:
            print(
                "Note: InfluxDB data was not part of this backup and was not "
                "restored. External InfluxDB is not covered by EMS "
                "backup/restore."
            )
    print()
    print("Recommended next step:")
    print(DIAGNOSE_HINT)
    if sys.stdin.isatty():
        choice = prompt_text("Run diagnose now? [y/n]", default="n")
        if choice and choice.strip().lower().startswith("y"):
            diag_args = make_args(
                command="diagnose",
                config=args.config if getattr(args, "config_explicit", False) else None,
                runtime_state=getattr(args, "runtime_state", None),
                dashboard_auth=getattr(args, "dashboard_auth", None),
                json=False,
                deep=True,
                hardware=False,
                support_bundle=False,
                control=False,
                control_quality=False,
                quality=False,
                sample_seconds=0,
                output=None,
            )
            diag_args.config = resolve_config_path(diag_args)
            handle_diagnose_command(diag_args)


def handle_backup_restore(args, config, archive_path, interactive):
    if not archive_path:
        return fail("restore requires a backup file path", code=2)
    if not os.path.isfile(archive_path):
        return fail(f"backup not found: {archive_path}")

    encrypted = backup_mod.is_encrypted(archive_path)
    if encrypted and not interactive:
        return fail(
            "backup is password protected; interactive restore is required "
            "to enter the password"
        )

    password = resolve_backup_password(args, archive_path, interactive)

    # Inspect first so restore dispatch uses the backup type from the manifest.
    try:
        info = backup_mod.inspect_backup(archive_path, password=password)
    except backup_mod.BackupPasswordError as exc:
        return fail(str(exc))
    except backup_mod.BackupError as exc:
        return fail(str(exc))
    manifest = info.get("manifest") or {}
    backup_type = manifest.get("backup_type", "config")
    if backup_type == "influxdb":
        return handle_backup_restore_influxdb(
            args, config, archive_path, manifest, password, interactive
        )
    is_databases = backup_type == "databases"

    # Dry-run never creates rollbacks and never resolves conflicts; it prints
    # the plan (including conflicts) and exits.
    if args.dry_run:
        try:
            result = backup_mod.restore_backup(
                archive_path,
                base_dir=BASE_DIR,
                password=password,
                dry_run=True,
            )
        except backup_mod.BackupPasswordError as exc:
            return fail(str(exc))
        except backup_mod.BackupError as exc:
            return fail(str(exc))
        print()
        print_restore_actions(result["actions"])
        print("\nDry run: no files were changed and no rollback was created.")
        return 0

    # Rollback decision.
    do_rollback = args.rollback
    if do_rollback is None:
        if interactive and sys.stdin.isatty():
            label = "database" if is_databases else "config"
            choice = prompt_text(
                f"Create rollback {label} backup before restore? [y/n/a]",
                default="y",
            )
            if choice is None or choice.lower().startswith("a"):
                print("Aborted.")
                return 0
            do_rollback = choice.lower().startswith("y")
        else:
            do_rollback = False

    # Source and rollback passwords are intentionally independent.
    rollback_password = None
    if do_rollback and interactive and sys.stdin.isatty():
        rollback_password, status = prompt_optional_rollback_password()
        if status == "abort":
            print("Aborted.")
            return 0

    if do_rollback:
        try:
            if is_databases:
                rollback_path = backup_mod.create_database_rollback_backup(
                    config,
                    os.path.basename(archive_path),
                    base_dir=BASE_DIR,
                    password=rollback_password,
                )
            else:
                rollback_path = backup_mod.create_rollback_backup(
                    config,
                    os.path.basename(archive_path),
                    password=rollback_password,
                    **backup_path_kwargs(args, config),
                )
        except backup_mod.BackupError as exc:
            return fail(f"rollback backup failed; restore not started: {exc}")
        print(f"Rollback backup created:\n  {rollback_path}")

    on_conflict = args.on_conflict
    conflict_resolver = None
    if on_conflict is None:
        if interactive and sys.stdin.isatty():
            conflict_resolver = make_interactive_conflict_resolver(
                args, config, archive_path, password
            )
            on_conflict = "abort"
        else:
            on_conflict = "abort"

    try:
        result = backup_mod.restore_backup(
            archive_path,
            base_dir=BASE_DIR,
            password=password,
            on_conflict=on_conflict,
            conflict_resolver=conflict_resolver,
            dry_run=args.dry_run,
        )
    except backup_mod.BackupPasswordError as exc:
        return fail(str(exc))
    except backup_mod.BackupError as exc:
        return fail(str(exc))

    print()
    print_restore_actions(result["actions"])

    print_restore_done(
        args,
        config,
        backup_type=backup_type,
        influx=manifest.get("influxdb"),
        archive_path=archive_path,
    )
    return 0


def handle_backup_inspect(archive_path, password=None):
    if not archive_path:
        return fail("inspect requires a backup file path", code=2)
    try:
        info = backup_mod.inspect_backup(archive_path, password=password)
    except backup_mod.BackupPasswordError as exc:
        return fail(str(exc))
    except backup_mod.BackupError as exc:
        return fail(str(exc))

    print(f"Backup: {archive_path}")
    if info["manifest"] is None:
        print("  encrypted: True")
        print("  (password required to read the manifest)")
        return 0
    print_backup_manifest(info["manifest"])
    return 0


def handle_backup_diff(args, archive_path):
    if not archive_path:
        return fail("diff requires a backup file path", code=2)
    if not args.diff_file:
        return fail("diff requires --file <path>", code=2)
    password = resolve_backup_password(args, archive_path, interactive=True)
    try:
        result = backup_mod.diff_backup_file(
            archive_path,
            args.diff_file,
            base_dir=BASE_DIR,
            password=password,
        )
    except backup_mod.BackupPasswordError as exc:
        return fail(str(exc))
    except backup_mod.BackupError as exc:
        return fail(str(exc))

    if result["binary"]:
        print(result["text"])
    else:
        print(result["text"] or "(no differences)")
    return 0


def backup_interactive_args(args):
    """Build a backup args namespace with interactive-friendly defaults."""

    return make_args(
        config=getattr(args, "config", None),
        runtime_state=getattr(args, "runtime_state", None),
        dashboard_auth=getattr(args, "dashboard_auth", None),
        action=None,
        file=None,
        diff_file=None,
        type="config",
        compression_level=backup_mod.DEFAULT_COMPRESSION_LEVEL,
        password=False,
        encryption=backup_mod.DEFAULT_ENCRYPTION_ALGORITHM,
        chunk_size=None,
        kdf_iterations=None,
        on_conflict=None,
        rollback=None,
        dry_run=False,
    )


def run_backup_interactive(args, config):
    args = backup_interactive_args(args)
    menu = [
        ("create", "Create config backup"),
        ("create-db", "Create database backup"),
        ("create-influx", "Create InfluxDB backup"),
        ("restore", "Restore backup"),
        ("inspect", "Inspect backup"),
        ("quit", "Exit"),
    ]
    print()
    print("Backup / Restore")
    while True:
        choice = prompt_choice("Select an action", menu)
        try:
            if choice == "quit":
                return 0
            if choice == "create":
                handle_backup_create(args, config)
            elif choice == "create-db":
                handle_backup_create_database(args, config)
            elif choice == "create-influx":
                handle_backup_create_influxdb(args, config)
            elif choice == "restore":
                archive_path = prompt_backup_selection()
                if archive_path:
                    handle_backup_restore(
                        args, config, archive_path, interactive=True
                    )
            elif choice == "inspect":
                archive_path = prompt_backup_selection()
                if archive_path:
                    password = resolve_backup_password(
                        args, archive_path, interactive=True
                    )
                    handle_backup_inspect(archive_path, password=password)
        except (OSError, ValueError) as exc:
            print(f"ERROR: {exc}")


def prompt_backup_selection():
    files = list_backup_files()
    if files:
        print()
        print("Available backups:")
        for index, path in enumerate(files, start=1):
            print(f"  {index}. {os.path.basename(path)}")
        raw = prompt_text("Choose a number or enter a path")
        if raw is None or raw == "":
            return None
        if raw.isdigit():
            index = int(raw)
            if 1 <= index <= len(files):
                return files[index - 1]
            print("ERROR: invalid selection.")
            return None
        return raw
    raw = prompt_text("Enter backup file path")
    return raw or None


def handle_backup_command(args, config):
    action = getattr(args, "action", None)
    if action is None:
        return run_backup_interactive(args, config)
    if action == "create":
        return handle_backup_create(args, config)
    if action == "restore":
        return handle_backup_restore(args, config, args.file, interactive=True)
    if action == "inspect":
        password = resolve_backup_password(args, args.file, interactive=True) \
            if args.file and os.path.isfile(args.file) else None
        return handle_backup_inspect(args.file, password=password)
    if action == "diff":
        return handle_backup_diff(args, args.file)
    return fail(f"unknown backup action {action}", code=2)


def _json_value(value):
    return json.dumps(value, sort_keys=True)


def print_config_upgrade_plan(plan):
    comment_refresh_count = len(plan.get("comment_refresh", []))

    if not plan["changed"] and not comment_refresh_count:
        print("Config is already up to date.")
        return

    if not plan["changed"]:
        print("Config values are already up to date.")
        print(f"Outdated comment entries: {comment_refresh_count}")
        return

    print("Config upgrade plan:")
    print(f"  template: {os.path.relpath(plan['template_path'], BASE_DIR)}")
    print()

    if plan.get("schema_migrations"):
        print("Schema migrations:")
        for step in plan["schema_migrations"]:
            print(f"  {step['from']} -> {step['to']}: {step['description']}")
            for change in step.get("changes", []):
                if "old_value" in change:
                    print(
                        f"    Change {change['path']}: "
                        f"{_json_value(change['old_value'])} -> "
                        f"{_json_value(change['value'])}"
                    )
                else:
                    print(f"    {change['path']} = {_json_value(change['value'])}")
        print()

    if plan.get("refresh_defaults"):
        print("Refresh defaults (still at a default a later release replaced):")
        for line in config_mod.describe_refreshed_defaults(plan["refresh_defaults"]):
            print(f"  {line}")
        print()

    storage_moves = [change for change in plan.get("migrate", []) if change.get("path") == "storage"]
    if storage_moves:
        print("Move into the storage section (docs/technical/storage.md):")
        for change in storage_moves:
            print(f"  {change['value']}")
        print()

    if plan["add"]:
        print("Add:")
        for item in plan["add"]:
            print(f"  {item['path']} = {_json_value(item['value'])}")
        print()

    if plan.get("comment_add"):
        print(f"Add explanatory comments: {len(plan['comment_add'])}")
        print()

    print(f"Outdated comment entries: {comment_refresh_count}")
    print()

    if plan.get("format_changed"):
        print("Reformat according to config.template.json layout.")
        print()

    overwritten = [
        heading
        for heading, listed in (
            ("Schema migrations", plan.get("schema_migrations")),
            ("Refresh defaults", plan.get("refresh_defaults")),
        )
        if listed
    ]
    if overwritten:
        print(f"Only values listed under {' or '.join(overwritten)} will be overwritten.")
    else:
        print("No existing user values will be overwritten.")
    print("Missing keys will be added from config.template.json.")
    print("Review live-write settings before restarting EMS.")


def resolve_config_upgrade_backup_policy(args):
    if args.dry_run:
        return None, "ok"

    if args.yes:
        if args.backup is None:
            return None, "non-interactive config upgrade requires --backup or --no-backup"
        return bool(args.backup), "ok"

    if not sys.stdin.isatty():
        return None, "non-interactive config upgrade requires --yes and --backup or --no-backup"

    choice = prompt_text("Write upgraded config.json? [y/n]", default="n")
    if not choice or not choice.strip().lower().startswith("y"):
        return None, "abort"

    choice = prompt_text("Create config backup before writing? [y/n]", default="y")
    if choice is None:
        return None, "abort"
    return choice.strip().lower().startswith("y"), "ok"


def create_upgrade_backup(args, config):
    included, _ = backup_mod.collect_config_backup_files(
        config,
        **backup_path_kwargs(args, config),
    )
    if included:
        print_sensitive_warning(included)

    create_args = make_args(
        password=False,
        compression_level=backup_mod.DEFAULT_COMPRESSION_LEVEL,
        encryption=backup_mod.DEFAULT_ENCRYPTION_ALGORITHM,
        chunk_size=None,
        kdf_iterations=None,
    )
    password, status = resolve_create_password(create_args)
    if status == "abort":
        return None, "abort"
    if status == "error":
        return None, "backup password entry failed"

    options, error = resolve_backup_create_options(create_args)
    if options is None:
        return None, f"backup options failed with exit code {error}"

    path = backup_mod.create_config_backup(
        config,
        backup_purpose="manual",
        password=password,
        encryption_options=options["encryption_options"],
        compression_level=options["compression_level"],
        **backup_path_kwargs(args, config),
    )
    return path, "ok"


def prompt_comment_refresh(count, *, upgrade=False):
    print()
    print(f"{count} comment entries differ from the current template.")
    print()
    if upgrade:
        print("Refresh explanatory comments as part of this upgrade?")
    else:
        print("Refresh explanatory comments from template?")
    print()
    print("This updates only _comment* entries.")
    if upgrade:
        print("The selected config upgrade will be written at the same time.")
    else:
        print("No configuration values will be modified.")
    print()
    choice = prompt_text("[y/N]")
    return bool(choice and choice.strip().lower().startswith("y"))


def resolve_comment_refresh_backup_policy():
    choice = prompt_text(
        "Create config backup before refreshing comments? [y/n]",
        default="y",
    )
    if choice is None:
        return None, "abort"
    return choice.strip().lower().startswith("y"), "ok"


def maybe_refresh_config_comments(args, config, *, layout=None):
    if args.yes or args.dry_run:
        return 0

    differences = config_mod.template_comment_differences(config, BASE_DIR)
    if not differences or not sys.stdin.isatty():
        return 0

    if not prompt_comment_refresh(len(differences)):
        return 0

    do_backup, policy_status = resolve_comment_refresh_backup_policy()
    if policy_status == "abort":
        print("Aborted.")
        return 0

    if not do_backup:
        print(
            "Continuing without backup. Existing config.json comments "
            "will be modified."
        )
    else:
        try:
            backup_path, backup_status = create_upgrade_backup(args, config)
        except backup_mod.BackupError as exc:
            return fail(f"backup failed; comments not refreshed: {exc}")
        if backup_status == "abort":
            print("Aborted.")
            return 0
        if backup_status != "ok":
            return fail(f"backup failed; comments not refreshed: {backup_status}")
        print(f"Backup created:\n  {backup_path}")

    refreshed, refreshed_items = config_mod.refresh_template_comments(
        config,
        BASE_DIR,
    )
    moved = root_config_moved_since_read(args)
    if moved:
        return fail(moved, code=2)
    config_mod.write_config_json_atomic(
        args.config,
        refreshed,
        layout=layout,
    )
    print(f"Refreshed explanatory comments: {len(refreshed_items)}")
    return 0


def prompt_upgrade_comment_refresh(plan):
    differences = plan.get("comment_refresh", [])
    if not differences or not sys.stdin.isatty():
        return None
    if prompt_comment_refresh(len(differences), upgrade=True):
        return config_mod.refresh_template_comments(
            plan["upgraded_config"],
            BASE_DIR,
        )
    return None


def write_config_upgrade(args, config, updated_config, layout, do_backup):
    if do_backup:
        try:
            backup_path, backup_status = create_upgrade_backup(args, config)
        except backup_mod.BackupError as exc:
            return fail(f"backup failed; config.json not changed: {exc}")
        if backup_status == "abort":
            print("Aborted.")
            return 0
        if backup_status != "ok":
            return fail(f"backup failed; config.json not changed: {backup_status}")
        print(f"Backup created:\n  {backup_path}")
    else:
        print("Continuing without backup. Existing config.json will be modified.")

    moved = root_config_moved_since_read(args)
    if moved:
        return fail(moved, code=2)
    config_mod.write_config_json_atomic(
        args.config,
        updated_config,
        layout=layout,
    )
    print(f"Updated {args.config}")
    return 0


def resolve_config_init_backup_policy(args, plan):
    if args.dry_run:
        return False, "ok"

    needs_policy = plan["kind"] == "edited"
    if args.yes:
        if needs_policy and args.backup is None:
            return None, "non-interactive config init requires --backup or --no-backup for edited configs"
        return bool(args.backup), "ok"

    if needs_policy:
        do_backup = config_init_mod.ask_confirm(
            "Create backup before writing?",
            True,
        )
        return do_backup, "ok"

    return bool(args.backup), "ok"


def handle_config_init_command(args, config):
    waiting = root_config_waiting(BASE_DIR)
    if waiting is not None and os.path.abspath(args.config) == os.path.abspath(os.path.join(BASE_DIR, "config", "config.json")):
        return fail(
            f"config.json is still at the install root ({waiting}); config init would write a second one "
            "beside it. Start the EMS once, which moves it to config/config.json, or run config init without "
            "--config or EMS_CONFIG_FILE to edit it where it is.",
            code=2,
        )
    config_exists = os.path.exists(args.config)
    if args.yes and not args.dry_run and config_exists:
        kind = config_init_mod.classify_config(config, config_exists, BASE_DIR)
        if kind == "edited" and args.backup is None:
            return fail(
                "non-interactive config init requires --backup or --no-backup for edited configs",
                code=2,
            )
    operation_in_runtime = runtime_state_holds_operation(args, config)
    try:
        updated, plan = config_init_mod.run_config_init(
            config=config,
            config_exists=config_exists,
            config_path=args.config,
            base_dir=BASE_DIR,
            dry_run=args.dry_run,
            yes=args.yes,
            analytics=getattr(args, "analytics", False),
            operation_in_runtime=operation_in_runtime,
            runtime_path=resolve_runtime_path(args, config),
        )
    except config_mod.ConfigUpgradeError as exc:
        return fail(str(exc), code=2)
    except config_init_mod.ConfigInitError as exc:
        return fail(str(exc), code=2)

    if args.dry_run or updated is None:
        return 0

    do_backup, status = resolve_config_init_backup_policy(args, plan)
    if status != "ok":
        return fail(status, code=2)

    if do_backup and config_exists:
        try:
            backup_path, backup_status = create_upgrade_backup(args, config)
        except backup_mod.BackupError as exc:
            return fail(f"backup failed; config.json not changed: {exc}")
        if backup_status == "abort":
            print("Aborted.")
            return 0
        if backup_status != "ok":
            return fail(f"backup failed; config.json not changed: {backup_status}")
        print(f"Backup created:\n  {backup_path}")
    elif plan["kind"] == "edited":
        print("Continuing without backup. Existing config.json will be modified.")

    moved = root_config_moved_since_read(args)
    if moved:
        return fail(moved, code=2)
    config_mod.write_config_json_atomic(
        args.config,
        updated,
        layout=plan.get("layout"),
    )
    print("Config updated.")
    config_init_follow_up(args, updated, operation_in_runtime=operation_in_runtime)
    return 0


def runtime_state_holds_operation(args, config):
    """Whether a runtime state the EMS keeps already holds the operating values.

    Then the next start runs its values, not the config's: the file, or its
    last good copy, which that start puts back. A state the next start builds
    afresh from the config does not count (ems.runtime_state.kept_runtime_state).
    """

    return kept_runtime_state(resolve_runtime_path(args, config), args.config) is not None


def config_init_follow_up(args, written, *, operation_in_runtime):
    """After config init wrote the config: where the answers live; at a terminal and without --yes, a read-only test and the dashboard password."""

    config_init_mod.print_value_homes(
        args.config, resolve_runtime_path(args, written), operation_in_runtime=operation_in_runtime
    )
    if config_init_mod.at_terminal() and not getattr(args, "yes", False):
        print()
        try:
            if config_init_mod.ask_confirm("Test the grid meter and the devices now? It only reads from them.", True):
                check_setup_connections(args, written)
            offer_dashboard_password(args, written)
        except (EOFError, config_init_mod.ConfigInitError):
            print()
            print("Input ended; the config is written.")
    config_init_mod.print_next_steps()


def check_setup_connections(args, written):
    """Read the grid meter for a few seconds and each local-API device once, as config init wrote them."""

    print()
    handle_grid_meter_command(
        argparse.Namespace(**{**vars(args), "action": "test", "duration": 5, "interval": 1.0}), written
    )
    for device in written.get("devices") or []:
        if (
            not isinstance(device, dict)
            or not device.get("ip")
            or is_read_only_device_config(device)
            or is_zendure_mqtt_device_config(device)
        ):
            continue
        name, host = device.get("name", "(unnamed)"), device["ip"]
        try:
            identity = config_init_mod.read_device_identity(host)
        except config_init_mod.DeviceProbeError as exc:
            print(f"Device {name} at {host}: not reached, {exc}")
            continue
        print(f"Device {name} at {host}: {config_init_mod.identity_text(identity)}")
        if identity.serial and device.get("sn") != identity.serial:
            print(
                f"  config.json holds serial {device.get('sn')}; every write carries the serial, "
                f"so it must be the device's own: {identity.serial}"
            )


def offer_dashboard_password(args, written):
    """Offer the dashboard password where the dashboard is on and has none, since it accepts no change before a login."""

    dashboard = written.get("dashboard") if isinstance(written.get("dashboard"), dict) else {}
    if not config_mod.safe_bool(dashboard.get("enabled"), False):
        return
    auth_path = resolve_dashboard_auth_path(args, written)
    if dashboard_auth.auth_configured(auth_path):
        return
    later = "Set it later with: python3 emsctl.py dashboard set-password"
    if not config_init_mod.ask_confirm(
        "The dashboard accepts changes only after a login. Set its password now?", True
    ):
        print(later)
        return
    try:
        password = prompt_new_password(argparse.Namespace())
        dashboard_auth.write_password_file(auth_path, password)
    except (ValueError, OSError) as exc:
        print(f"{exc}. {later}")
        return
    print(f"dashboard auth configured: {auth_path}")


def handle_config_migrate_zendure_command(args, config):
    """Plan (dry-run) or apply the EMS-owned Zendure MQTT control migration.

    EMS/Core owns config semantics: this renders the exact plan and applies it
    only on explicit operator confirmation, never silently.
    """

    import json as _json

    from ems.zendure_mqtt.migration import (
        ZendureMqttMigrationError,
        migrate_zendure_mqtt_control_configs,
        plan_zendure_mqtt_migration,
    )

    changes = plan_zendure_mqtt_migration(config)
    plan = [
        {
            "device": change.device,
            "action": change.action,
            "hardware_profile": change.hardware_profile,
            "power_write_profile": change.power_write_profile,
            "code": change.code,
            "severity": change.severity,
            "message": change.message,
        }
        for change in changes
    ]

    if args.json and plan and not args.dry_run and not args.yes:
        return fail(
            "--json applies only with --yes, or plans with --dry-run",
            code=2,
        )

    if args.json:
        print(_json.dumps({"changes": plan, "count": len(plan)}, indent=2))
    elif not plan:
        print("No Zendure MQTT control migration is needed.")
    else:
        print("Planned Zendure MQTT control migration:")
        for entry in plan:
            print(f"  - {entry['device']}: {entry['action']} — {entry['message']}")

    if args.dry_run or not plan:
        return 0

    try:
        migrated, _warnings = migrate_zendure_mqtt_control_configs(config)
    except ZendureMqttMigrationError as exc:
        report = sys.stderr if args.json else sys.stdout
        print("Refused: the migrated config would be invalid.", file=report)
        for err in exc.errors:
            print(f"  - {err.get('code')}: {err.get('message')}", file=report)
        return fail("zendure_mqtt_control_migration_invalid", code=2)
    do_backup, status = resolve_config_upgrade_backup_policy(args)
    if status == "abort":
        print("Aborted.")
        return 0
    if status != "ok":
        return fail(status, code=2)
    if args.json:
        with contextlib.redirect_stdout(sys.stderr):
            result = write_config_upgrade(args, config, migrated, None, do_backup)
    else:
        result = write_config_upgrade(args, config, migrated, None, do_backup)
    if result != 0:
        return result
    print(
        f"Applied Zendure MQTT control migration to {len(plan)} device(s).",
        file=sys.stderr if args.json else sys.stdout,
    )
    return 0


def handle_config_command(args, config):
    if args.config_command == "init":
        return handle_config_init_command(args, config)

    if args.config_command == "migrate-zendure-mqtt":
        return handle_config_migrate_zendure_command(args, config)

    if args.config_command != "upgrade":
        return fail(f"unknown config command {args.config_command}", code=2)

    try:
        plan = config_mod.build_config_upgrade_plan(config, BASE_DIR)
    except config_mod.ConfigUpgradeError as exc:
        return fail(str(exc), code=2)
    compared = plan["upgraded_config"]
    if config_mod.CONFIG_REVISION_KEY not in config:
        compared = config_mod.without_defaults_revision(compared)
    rendered_config = config_mod.render_config_json(compared, plan.get("template_layout"))
    try:
        current_config_text = open(args.config).read()
    except OSError:
        current_config_text = None
    if current_config_text is not None and current_config_text != rendered_config:
        plan["changed"] = True
        plan["format_changed"] = True
    print_config_upgrade_plan(plan)
    if args.dry_run:
        return 0
    if not plan["changed"]:
        return maybe_refresh_config_comments(
            args,
            config,
            layout=plan.get("template_layout"),
        )

    do_backup, status = resolve_config_upgrade_backup_policy(args)
    if status == "abort":
        print("Aborted.")
        return 0
    if status != "ok":
        return fail(status, code=2)

    refreshed_comments = prompt_upgrade_comment_refresh(plan)
    if refreshed_comments is None:
        final_config = plan["upgraded_config"]
        refreshed_count = 0
    else:
        final_config, refreshed_items = refreshed_comments
        refreshed_count = len(refreshed_items)

    result = write_config_upgrade(
        args,
        config,
        final_config,
        plan.get("template_layout"),
        do_backup,
    )
    if result != 0:
        return result
    if refreshed_count:
        print(f"Refreshed explanatory comments: {refreshed_count}")
    return 0


def main(argv=None):
    try:
        maybe_drop_privileges()
    except PrivilegeDropError as exc:
        return fail(str(exc), code=2)

    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print_quick_help()
        return 0

    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        args.config_explicit = args.config is not None
        args.config = resolve_config_path(args)

        if args.command == "diagnose":
            return handle_diagnose_command(args)

        if args.command == "config" and args.config_command == "upgrade":
            if not os.path.exists(args.config):
                return fail(
                    f"config file does not exist: {args.config}\n"
                    "Copy config.template.json first, then run config upgrade.",
                    code=2,
                )

        if (
            args.config_explicit
            and not os.path.exists(args.config)
            and (args.command in RUNTIME_EDIT_COMMANDS or (args.command == "forecast" and args.action is not None))
        ):
            return fail(
                f"config file does not exist: {args.config}\n"
                "Check the --config path; nothing was changed.",
                code=2,
            )

        config = load_config(args.config)

        if args.command == "help":
            parser.print_help()
            return 0

        if args.command == "examples":
            print_examples()
            return 0

        if args.command in ("interactive", "menu"):
            return run_interactive(args, config)

        if args.command == "completion":
            if args.shell == "bash":
                print(completion_script_bash(config), end="")
            elif args.shell == "zsh":
                print(completion_script_zsh(config), end="")
            else:
                raise ValueError(f"unknown completion shell {args.shell}")
            return 0

        if args.command == "dashboard":
            return handle_dashboard_command(args, config)

        if args.command == "influx":
            return handle_influx_command(args, config)

        if args.command == "config":
            return handle_config_command(args, config)

        if args.command == "backup":
            return handle_backup_command(args, config)

        if args.command == "grid-meter":
            return handle_grid_meter_command(args, config)

        if args.command == "schedule":
            return handle_schedule_command(args, config)

        if args.command in ("settings", "get", "set"):
            return handle_settings_command(args, config)

        if args.command == "forecast" and args.action is None:
            return forecast_cli.handle_forecast_command(args, resolve_runtime_path(args, config), config)

        runtime_path = resolve_runtime_path(args, config)
        runtime_state, created = open_runtime_state(runtime_path, config)
        state = runtime_state.snapshot()

        if args.command == "status":
            if created:
                runtime_state.save_atomic()
            print_status(
                runtime_path,
                state,
                live_device_settings(runtime_path, config),
                builtin_broker=builtin_broker_view(
                    config,
                    os.path.dirname(os.path.abspath(args.config)),
                    os.path.dirname(os.path.abspath(runtime_path)),
                    install_root=BASE_DIR,
                    runtime_path=runtime_path,
                ),
            )
            return 0

        if args.command == "winter" and args.action == "status":
            ensure_no_value(args)
            if created:
                runtime_state.save_atomic()
            print_status(runtime_path, {
                "winter": state.get("winter", {})
            })
            return 0

        if args.command == "ac-charge" and args.action == "status":
            ensure_no_value(args)
            if created:
                runtime_state.save_atomic()
            print_status(runtime_path, {
                "ac_charge_control": state.get("ac_charge_control", {})
            })
            return 0

        if args.command == "battery-care" and args.action == "status":
            ensure_no_value(args)
            if created:
                runtime_state.save_atomic()
            print_status(runtime_path, {
                "battery_care": state.get("battery_care", {})
            })
            return 0

        if args.command == "frost-recorder" and args.action == "status":
            ensure_no_value(args)
            if created:
                runtime_state.save_atomic()
            print_status(
                runtime_path,
                {"diagnostics": state.get("diagnostics", {})},
                frost_trace=str(diagnose_frost_placement(config, runtime_path).path),
            )
            return 0

        if args.command == "full-charge-assist" and args.action == "status":
            ensure_no_value(args)
            if created:
                runtime_state.save_atomic()
            print_status(runtime_path, {
                "battery_full_charge_assist": state.get("battery_full_charge_assist", {})
            })
            return 0

        if args.command == "device" and args.action == "ac-mode" and args.value is None:
            devices = state.get("devices", {})
            if not isinstance(devices, dict) or args.name not in devices:
                known = (
                    ", ".join(sorted(devices))
                    if isinstance(devices, dict)
                    else ""
                )
                raise ValueError(
                    f"unknown device {args.name}; known devices: {known or '(none)'}"
                )
            if created:
                runtime_state.save_atomic()
            print_device_ac_mode_status(args.name, devices[args.name])
            return 0

        if args.command not in RUNTIME_COMMAND_SCOPES:
            raise ValueError(f"unknown command {args.command}")
        result = run_runtime_command(
            runtime_state,
            config,
            args.command,
            args.action,
            args.value,
            device=getattr(args, "name", None),
        )
        if args.command == "device" and args.action == "ac-charge-power":
            watts = result["state"]["ac_charge_power_w"]
            power = "the device's maximum" if watts is None else f"{watts} W"
            print(f"Set {args.name} AC charge power to {power}.")
        else:
            print(f"updated {runtime_path}")
        return 0

    except (ValueError, backup_mod.BackupError) as exc:
        return fail(str(exc))
    except OSError as exc:
        return fail(f"{exc.strerror or exc}: {exc.filename or ''}".rstrip(": "))
    except KeyboardInterrupt:
        print()
        return fail("cancelled", code=130)


if __name__ == "__main__":
    sys.exit(main())

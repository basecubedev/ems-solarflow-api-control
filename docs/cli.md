# CLI Tool

`emsctl.py` safely edits the configured runtime-state file.

Runtime-state edits and an ordinary `diagnose` contact no hardware and no Home
Assistant. Three commands do reach the network, read-only and with short
timeouts: `diagnose --hardware` probes configured grid meters and Zendure read
endpoints, `grid-meter test` reads the configured meter, and `config init` at a
terminal reads each device it is told about once and, if you say yes, tests the
meter and the devices ([Config Commands](#config-commands)). None writes device
state.

## Quickstart

Running the CLI without arguments prints a short start screen:

```bash
python3 emsctl.py
```

Start with the interactive menu, built-in help, or the command cookbook:

```bash
python3 emsctl.py interactive
python3 emsctl.py --help
python3 emsctl.py examples
```

Common runtime edits. A device is named as it is in `config.json`: `INV_1`,
`INV_2`, … in a config the Admin Console wrote, `WR1`, `WR2` in the template.
The examples use `WR1`; `python3 emsctl.py status` lists the names yours uses.

```bash
python3 emsctl.py status
python3 emsctl.py system disable
python3 emsctl.py system max-power 1200
python3 emsctl.py device WR1 max-power 600
python3 emsctl.py device WR1 ac-mode output
python3 emsctl.py device WR1 ac-charge-power 200
python3 emsctl.py device WR1 ac-mode input
python3 emsctl.py device WR1 offgrid eco
python3 emsctl.py winter enable
python3 emsctl.py dashboard auth-status
python3 emsctl.py diagnose
```

Every operating value also has a name, the same in every file and tool, so you
need not know which file holds a setting
([Settings by name](#settings-by-name)):

```bash
python3 emsctl.py settings
python3 emsctl.py get winter.months
python3 emsctl.py set system.output_control.ramp_up_w_per_cycle 400
```

## Diagnose

`diagnose` is designed for local support/debug output. Normal diagnose is
read-only and does not contact Zendure hardware, MQTT, Shelly, or other
external services.

```bash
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
```

## Diagnose Command Matrix

| Command | Purpose |
| --- | --- |
| `diagnose` | Installation health |
| `diagnose --deep` | Advanced health checks |
| `diagnose --hardware` | Hardware connectivity |
| `diagnose --control` | Explain EMS decisions |
| `diagnose --control-quality` | Evaluate EMS quality |
| `diagnose --support-bundle` | Generate support bundle |

Use `diagnose` first when something is unclear. Use `--control` when EMS is
running but the current output looks surprising. Use `--control-quality` when
the system regulates but export/import, PV usage, or SOC balancing looks poor
over time. Use `--support-bundle` before opening a GitHub issue or forum
support request.

Normal `diagnose` compares `config.json` with `config.template.json` and warns
about each key the config lacks. The template's device entry describes a device
the EMS controls over its local API, so a device entry is held to it only where
those keys apply. A device controlled over MQTT is not asked for `ip` or `sn`,
because it is reached through its broker, nor for the keys that only feed state
reconciliation (`smart_mode`, `min_soc`, `max_soc`, `winter_policy`), because
the EMS reconciles no device state over MQTT. A device the EMS only reads (an
external MQTT device, a telemetry-only Zendure MQTT device, an E3/DC) is asked
for none of them.

Normal `diagnose` also includes the optional battery full-charge assist section.
It reads the core EMS state database when present and reports per-device
`last_full_charge_at`, `next_due_at`, pending restore flags, and read-only
firmware diagnostics. Diagnose does not create the assist database.

Modes:

- `--json` prints the same result structure as machine-readable JSON. The
  diagnose API contract is versioned with top-level `schema_version: 1`.
- `--deep` adds local operational checks: runtime-state plausibility, SQLite
  integrity/table summaries, Docker host hints, and a dashboard loopback check
  when enabled.
- `--hardware` performs explicit short-timeout read-only network probes for
  configured grid meters and Zendure read endpoints. It never writes hardware
  state. The output also includes compact grid-meter and per-device
  communication health (see "Communication health" below).
- `--control` explains the current regulation path: grid power, filtered grid
  power, target output, final output, deadband state, device allocation, SOC
  protection, write-path blockers, and likely root causes. The cycle values come
  from the live control snapshot the running EMS writes after every control
  cycle, `control-status.json` in its live directory, by default `live/`
  beside the runtime-state file (`data/live/control-status.json` in new
  generated configs, see [storage.md](technical/storage.md) and
  [runtime-state.md](technical/runtime-state.md#live-control-snapshot)); the
  settings come from config and runtime-state. A snapshot that is missing (the
  EMS is not running, or has not finished a cycle), unreadable, or older than
  three loop intervals and at least 60 s is a warning, and its values are not
  shown as current.
- `--sample-seconds N` can be combined with `--control` or `--control-quality`
  to watch the live snapshot for N seconds (at most 60 reads, about one a
  second) and evaluate the cycles the EMS completed in that window. Without it,
  both use the last 30 cycles the EMS keeps in the snapshot. The output reports
  average/min/max, standard deviation, sign changes, and stale/noisy meter
  hints.
- `--control-quality` or `--quality` evaluates real operation over those
  samples: export/import quality, a coarse regulation quality score, PV usage
  plausibility, SOC balancing, and higher-level root-cause hints. The status,
  its warnings, the score and the meter's sign changes are judged from the
  [grid target](technical/control-logic.md#grid-target) in effect at each
  sample, so a target the regulation holds counts as on target. The import and
  export fields describe the meter readings themselves; the fields named for
  the target (`max_below_target_w`, `below_target_duration_percent`, …) give
  the readings less the target.
- `--support-bundle` creates a redacted ZIP with a stable file layout:
  `diagnosis.json`, `diagnosis.txt`, `control-diagnostics.json`,
  `control-diagnostics.txt`, `control-quality.json`, `control-quality.txt`,
  `redacted-config.json`, `runtime-state.json`, `frost-trace.jsonl` (what a
  cold battery and the EMS did, empty when the frost recorder, off by
  default, kept no trace) and
  `bundle-metadata.json`.
  Without `--output` it is written to `data/support/ems-diagnose-<time>.zip`,
  the directory Docker keeps on the host.
  It collects the control and control-quality sections whether or not you also
  pass their flags, so the bundle is complete on its own — the point of one is
  not needing a second round trip.

Control interpretation:

- `Control disabled` means runtime control is explicitly off.
- `Dry run enabled` means EMS calculates targets but skips hardware writes.
- `Deadband active` means the filtered meter value is inside the configured
  threshold and output may be held.
- `Grid meter signal appears noisy` means frequent sign changes or high
  variance were observed in local samples.
- `Minimum SOC protection active` means at least one device is at or below its
  minimum SOC.
- Runtime AC input mode is shown as blocked device writes in control
  explanation data. AC input devices are excluded from normal output allocation
  until their runtime intent returns to output mode and `acMode=2` has been
  reconciled.

## Communication health

`diagnose --hardware` reports lightweight communication health so intermittent
read/write problems are visible without digging through logs:

```text
Grid meter health:
  provider: Shelly
  status: ok
  last success: 3s ago
  consecutive errors: 0
  last latency: 42 ms
  stale value used: no

Device health:
  WR1:
    read: ok, last success 2s ago, consecutive errors 0, last latency 180 ms
    write: ok, last success 35s ago, consecutive errors 0
```

- **Grid-meter health** tracks reads of the configured grid meter (Shelly,
  EcoTracker, Tasmota, MQTT, E3/DC, ...). `stale value used: yes` means the read
  failed, no fresh MQTT value arrived, or a cached MQTT value exceeded
  `grid_meter.max_age_seconds`; EMS kept the last known value rather than
  reacting to a bad reading. This is intentional fallback behavior, not a
  control bug.
- **Device read/write health** is tracked separately per device. Reads and
  writes never share state: a device can be readable while writes fail or are
  intentionally blocked (for example a device parked in AC-input mode).
- **Status** is `ok` (recent success), `degraded` (recent failures or a stale
  value, but still a recent good value), `failed` (no recent good value or
  repeated consecutive failures), or `unknown` (nothing attempted yet).

Health counters are in-memory only and reset when EMS restarts; they describe
current runtime health, not long-term history.

Runtime communication health is kept in memory by the running EMS process. It
resets when EMS restarts and is intended for live diagnostics, dashboard/API
exposure, or future telemetry export.

`emsctl diagnose --hardware` is a fresh read-only probe from the CLI process. It
checks the currently configured meter and devices at the time the command is
run. It does not read historic runtime counters from the running EMS process.

Repeated grid-meter read timeouts (for example Shelly `ReadTimeoutError` on
`/rpc/Shelly.GetStatus`) usually indicate a slow or unresponsive meter or a
flaky network, not an EMS control problem. Power-cycling the meter often clears
it. Use `grid-meter test` to confirm:

```bash
python3 emsctl.py grid-meter test
python3 emsctl.py grid-meter test --duration 120 --interval 1
```

```text
Grid meter read test: Shelly 192.168.100.93
Duration: 120s
Reads: 120
OK: 117
Failed: 3
p50 latency: 42 ms
p95 latency: 310 ms
max latency: 3012 ms
```

For MQTT grid meters the command subscribes through the configured broker and
reports `Latest power` once a fresh value has arrived. If the broker is
reachable but the topic is wrong or stale, the output says no fresh MQTT value
was received.

`grid-meter test` is read-only and does not write to any device. It exits
non-zero if any read fails.

## AC mode runtime role

```bash
python3 emsctl.py device WR1 ac-mode output
python3 emsctl.py device WR1 ac-charge-power 200
python3 emsctl.py device WR1 ac-mode input
```

`ac-mode output` writes `runtime_role=ac_output` to runtime-state. The
controller reconciles the inverter to `acMode=2` during the normal control loop
and allows normal EMS output allocation. `ac-mode input` writes
`runtime_role=ac_input`, targets `acMode=1`, and excludes the device from
normal EMS output allocation. `emsctl` changes runtime-state only and does not
write raw `acMode` numbers or contact inverter hardware. While the EMS or that
device is switched off, the controller writes nothing to it, so a new role takes
effect only once control is on again; to stop a charge meanwhile, use the
Zendure app.

AC charge power is runtime-only:

```bash
python3 emsctl.py device WR1 ac-charge-power 200
python3 emsctl.py device WR1 ac-mode input

# Later return to normal EMS output regulation
python3 emsctl.py device WR1 ac-mode output
```

`ac-charge-power` writes `ac_charge_power_w` to runtime-state and preserves
the current runtime role. The controller applies it as Zendure `inputLimit` on
the next EMS loop only while the device role is `ac_input`, and only when
telemetry reports a different current `inputLimit`, or none at all. While the
role is `ac_output`, the stored charge power is ignored for hardware writes so
it can be prepared before switching to input mode. Setting it never starts a charge on
its own.

Without a charge power, `ac-mode input` charges at the device's maximum, its
charge ceiling: the ceiling it reports, else its model's rating, never above
`max_charge_power_w`. A device whose model the hardware catalogue does not
identify or list as AC chargeable, or that refuses a charge or names no
ceiling, is held at `0` instead, said once as `ac_input_maximum_unknown`. The device's `ac-charge on|off` switch is about charging from surplus
and does not enter into it. `ac-charge-power max` clears an entered power and
goes back to that maximum, and `0` holds the device in AC input without
charging from the grid. Set the power before `ac-mode input`: the other way
round the device charges at its maximum for the cycle in between. Until
2026-11-13 an `ac_input` role without a power left the `inputLimit` the device
held; where that served as a park, set `ac-charge-power 0` before updating.

**Not to be confused with `max_charge_power_w`**, whose name is one word away
and whose job is a different one:

| | `ac_charge_power_w` | `max_charge_power_w` |
|---|---|---|
| Where | runtime-state, per device | `config.json`, per device |
| Set with | `emsctl device WR1 ac-charge-power N` | the config file or Admin |
| What it is | the exact `inputLimit` to hold | an upper bound on surplus charging and on an AC-input role's default power |
| Who reads it | the runtime AC-mode reconciler, while the role is `ac_input` | the surplus charge regulator, and the AC-mode reconciler for a role without a power |
| Effect of setting it | none until the role is `ac_input` | caps the share this device may take, and the maximum an AC-input role without a power charges at |

If the aim is "this device may charge from surplus, but never above N watts",
the one to set is `max_charge_power_w`. `0` there means "ask the device for its
own ceiling", which is what `chargeMaxLimit` reports, or the model's rated
charge power when it reports none — never "no charging".

A start that found neither `runtime-state.json` nor its last good copy
readable, and so runs with control off, is reported as the error
`runtime_state_unusable` once that state is in the file, until control is
switched on again (see
[Runtime state](technical/runtime-state.md)).

A config that still holds template placeholders is reported as a warning,
`template_placeholders_safe_mode`, with every field that keeps EMS in safe mode
(a device field also names the device). It is judged the way EMS loads the
file. `--control` then
shows the dry run EMS actually runs with and names the same fields as the first
likely cause. A warning rather than an error, because safe mode is a state EMS
chose: the exit code stays 0, and a Guided Upgrade health check still passes. A
config.json nested too deeply to check is reported as
`template_placeholders_unknown`.

`diagnose --control` also reports what AC charging is configured to do: whether
it is enabled (runtime state winning over config, the way the loop resolves it),
the derived entry/exit band, the installation limit, which devices are
permitted to charge, and which are refused by what config alone can tell — a
pinned model without an AC charge path, an MQTT device whose pin names no known
model, a telemetry-only device. What a device's own report leaves out is only
seen by the running EMS, so the block points at `event=ac_charge_refused` for
it. The *current direction* is not there — the regulator never
writes its decision to runtime state, so the block points at
`event=ac_charge_direction` instead of leaving a reader to conclude that nothing
is happening.

Control quality interpretation:

- The quality score is a coarse support indicator from 0 to 100, not a
  certified measurement. It starts at 100 and subtracts bounded penalties for
  average grid deviation, export duration, export peaks, and large import
  peaks.
- `excellent`, `good`, `acceptable`, `poor`, and `critical` are intended for
  triage. Use the detailed export/import metrics to understand the cause.
- Export peaks mean grid power went below the grid target (0 W unless one is
  set) during the sample window. Short small peaks can be normal; long or large
  peaks indicate the target is not being held consistently.
- PV diagnostics can show that PV telemetry is missing, PV is likely limited by
  system/device limits, or PV is available but not used. It cannot prove a
  hardware fault without additional read-only hardware checks.
- SOC balancing warnings mean the SOC spread is high, a low-SOC device is
  contributing more than expected, or a device is protected by minimum SOC.

Exit codes:

```text
0  diagnose status is ok or warning
1  at least one diagnostic error was found
2  invalid CLI usage
```

Before opening an issue:

```bash
python3 emsctl.py diagnose --support-bundle
```

Attach the generated ZIP. The bundle is redacted and includes the diagnostic
summary, redacted config/runtime-state snapshots, bundle metadata, and
control/quality diagnostics. Control files are present even when the
corresponding mode was not enabled so automated tooling can rely on the same
file names.

Machine-readable root causes always use this shape:

```json
{
  "code": "control_disabled",
  "severity": "warning",
  "title": "Control disabled",
  "message": "Control disabled",
  "suggested_next_check": "Review the related diagnose section for details."
}
```

## AC charging

AC charging from surplus is on by default (`ac_charge_control.enabled`) and can
be switched off and on again without restarting the EMS.

```bash
python3 emsctl.py ac-charge status
python3 emsctl.py ac-charge enable
python3 emsctl.py ac-charge disable

python3 emsctl.py device WR1 ac-charge on
python3 emsctl.py device WR1 ac-charge off
```

`ac-charge disable` stops the whole feature; the per-device switch takes a
single device out of it and leaves the rest charging. Both write runtime state,
which the EMS resolves ahead of `config.json`, so neither needs a restart.

Turning it off never leaves a device charging: the direction returns on the next
cycle, and a clean EMS shutdown returns any device it put into charge. See
[user/safety.md](user/safety.md) for what happens if the process is killed
instead.

Charging also requires the device's hardware model to have an established AC
charge path — a property of the model, not of the installation. A device that
refuses reports a stable reason rather than failing silently.

## AC discharging

Whether a device may supply the house is a per-device switch of its own,
seeded from the device's `ac_discharge_enabled`:

```bash
python3 emsctl.py device WR1 ac-discharge off
python3 emsctl.py device WR1 ac-discharge on
```

`off` ends a running discharge on the next cycle and keeps the device at `0`,
below `min_output_limit` and through the night/minSoc idle too; it may still
charge from surplus. The switch lives in `runtime-state.json` only. A value in
a device entry of `config.json` seeds it only where the runtime state holds
none yet; otherwise the next live start keeps the running value, removes the
file's and warns that it was not taken (docs/developer/settings-operation-store.md).

## Config Discovery

By default, `emsctl.py` uses this config lookup order:

```text
--config PATH
EMS_CONFIG_FILE
config.json next to emsctl.py, while config/config.json does not exist yet
config/config.json
```

A `config.json` next to `emsctl.py` waits for the next EMS start that names no
config file, which moves it to `config/config.json`. Until then emsctl reads it
where it is and says so on stderr (`diagnose` reports it as
`config_at_install_root`); it moves nothing itself. `config init` edits that
file and refuses to write a second config beside it in `config/`. A command
that would write the file after an EMS start moved it writes nothing and asks
to be run again. The recommended Docker setup uses `/app/config/config.json`
automatically.

Relative `storage` paths ([storage.md](technical/storage.md)) and the
dashboard `auth_file` are still resolved relative to the application
directory. The runtime-state path always
comes from the selected config unless `--runtime-state` is passed explicitly.

## Config Commands

`config init` is the optional first setup assistant. It helps fill common
settings and does not blindly replace edited configs.

It asks for the grid meter, the Zendure devices on the local API (address,
serial number, power, PV and battery size, SoC limits; a device switched off in
`config.json`, an inverter's kept second connection among them, and one
connected over MQTT stay as they are and are named), an E3/DC meter as a read-only device, the
total power, the dashboard, the time zone (`-` for the host's), the live files
directory (`-` for `live/` beside the runtime state) and analytics, and, on a fresh config or where the
config still holds them, the starting operating values: control on or off, the
minimum output limit, winter mode and the full-charge assist. Once a runtime state holds the operating values it asks none of them,
since the EMS runs the runtime state's: it names them and `emsctl set` instead.

At a terminal, with answers typed rather than piped in, it does three more
things, all read-only towards the hardware:

- After a device's address it reads the device's report once
  (`/properties/report`) and offers the serial number it names as the answer,
  with the model the hardware catalogue knows it as. A device that does not
  answer leaves the serial number to type, the one the config holds as the
  default; a serial the config holds otherwise than the device reports is
  named.
- After writing it offers a connection test: the grid meter is read for five
  seconds (`grid-meter test`) and each local-API device once.
- Where the dashboard is on and has no password, it offers to set one
  (`dashboard set-password`), since the dashboard accepts changes only after a
  login. Input that ends there leaves the written config as it is.

At the end it says which file holds which answers and lists the next steps.
`--yes`, `--dry-run` and answers piped in skip the three terminal steps and
reach no device. A runtime state counts as holding the operating values where
the next EMS start keeps it: the file or its last good copy, unless a fresh
setup's reset is pending or the template's placeholders seeded it.

Native Python:

```bash
python3 emsctl.py config init
python3 emsctl.py config init --dry-run
python3 emsctl.py config init --yes --backup
python3 emsctl.py config init --yes --no-backup
```

Docker:

```bash
docker compose exec ems python3 emsctl.py config init
```

Edited configs need an explicit backup decision for non-interactive writes:
use `--yes --backup` to create a backup first, or `--yes --no-backup` when you
intentionally do not want one.

A HomeWizard P1 Meter is paired on the way: after its address, `config init`
asks you to press the button on the meter and waits up to 60 s for it, then
stores the meter's serial and token. A meter that is already paired keeps its
pairing unless you answer yes to *Pair the P1 Meter again?*. A non-interactive
run keeps an existing pairing and refuses a meter that has none.

On an installation whose forecast is switched on, `config init` does not ask
whether InfluxDB analytics stays on: it does, until the forecast is switched off
(`emsctl forecast disable`).

`config upgrade` is different from `config init`. It fills missing persisted
keys after updates by comparing your config with `config.template.json`.
Dry-run output includes missing keys, values still at an old default under
**Refresh defaults** (see
[Old Defaults](technical/configuration.md#old-defaults)), missing explanatory
comments, and the
number of existing template-managed `_comment*` entries whose text differs from
the current template.

Native Python:

```bash
python3 emsctl.py config upgrade --dry-run
python3 emsctl.py config upgrade
```

Docker:

```bash
docker compose exec ems python3 emsctl.py config upgrade --dry-run
docker compose exec ems python3 emsctl.py config upgrade
```

When run interactively, `config upgrade` can optionally refresh outdated
template-managed explanatory comments after the normal upgrade completes. The
refresh changes only exact `_comment*` paths from the template; configuration
values and unknown user keys are preserved. Non-interactive `--yes` runs do not
prompt for or apply this comment refresh.

## Docker Usage

With the recommended Compose service name `ems`, common commands can be run
without an explicit config path:

```bash
docker compose exec ems python3 emsctl.py status
docker compose exec ems python3 emsctl.py interactive
docker compose exec ems python3 emsctl.py dashboard auth-status
docker compose exec ems python3 emsctl.py config init
docker compose exec ems python3 emsctl.py config upgrade --dry-run
docker compose exec ems python3 emsctl.py diagnose
docker compose exec ems python3 emsctl.py diagnose --control
docker compose exec ems python3 emsctl.py diagnose --control-quality --sample-seconds 60
docker compose exec ems python3 emsctl.py diagnose --deep
docker compose exec ems python3 emsctl.py diagnose --support-bundle
```

For unusual mounts or troubleshooting, an explicit config path still works:

```bash
docker compose exec ems python3 emsctl.py --config /app/config/config.json status
```

Each command group also has focused help:

```bash
python3 emsctl.py system --help
python3 emsctl.py device --help
python3 emsctl.py dashboard --help
```

## Interactive Mode

`interactive` opens a dependency-free menu for common runtime edits:

```bash
python3 emsctl.py interactive
```

Alias:

```bash
python3 emsctl.py menu
```

The menu works directly with Python standard input/output and does not require
Bash or Zsh completion setup. It can show status, edit system limits, toggle
winter mode, edit configured devices, show or manage dashboard authentication,
and open the Backup / Restore submenu (see [Backup / Restore](#backup--restore)).

Interactive mode preserves the same safety rules as direct commands:

- no Zendure hardware access
- no dashboard server access
- no plaintext password echo
- same value validation
- same atomic runtime-state writes

## Examples Command

`examples` prints a longer read-only cookbook grouped by topic:

```bash
python3 emsctl.py examples
```

This command does not create or modify the runtime-state file.

## Shell Completion

Completion is optional and generated without third-party packages. It is not
required for interactive mode.

Bash, current shell:

```bash
source <(python3 emsctl.py completion bash)
```

Bash, persistent user install:

```bash
mkdir -p ~/.local/share/bash-completion/completions
python3 emsctl.py completion bash > ~/.local/share/bash-completion/completions/emsctl
```

Zsh, current shell:

```bash
source <(python3 emsctl.py completion zsh)
```

The generated completion covers top-level commands, the word each command takes
first (its action or subcommand, read from the same parser that runs the
command), the values of the device actions that take one of a fixed set
(`offgrid`, `ac-mode`, `ac-charge` and the device settings), and configured
device names when `config.json` is readable. For
[settings by name](#settings-by-name) it completes the groups `settings` takes,
every operating value's name after `set`, those and the installation values'
names from the settings catalogue after `get`, and after `set <name>` the fixed
words that value takes (`on`/`off`, a choice's choices, `max`, a device
setting's words). The operating names are those of the devices a fresh runtime
state holds: every active device the EMS can control. Where a number or a name is
typed, it offers nothing, and after `--config`, `--runtime-state` or
`--dashboard-auth` given as a word of its own (`--config FILE`) it offers file
names. A device name with a space or a character outside ASCII letters, digits
and `. _ @ % + , / -` is left out. Completion generation does not create or
modify `runtime-state.json`.

The completion is registered for the command names `emsctl` and `emsctl.py`,
so it applies when emsctl is called by one of those names, for example through
a wrapper script named `emsctl` on the `PATH` that runs
`python3 /path/to/emsctl.py "$@"`. Typed as `python3 emsctl.py`, the shell
completes Python's arguments instead. Zsh needs its completion system loaded
(`autoload -Uz compinit && compinit`) before the script is sourced.

Use explicit config paths when generating completion for a non-default
installation:

```bash
python3 emsctl.py --config /etc/ems/config.json completion bash
python3 emsctl.py --config /etc/ems/config.json completion zsh
```

## Forecast Command

Without an action: the forecast the running EMS issued last, from
`forecast-status.json` in its live directory ([Forecast](user/dashboard/forecast.md)),
or, while the forecast is switched off, that it is.
`enable` and `disable` switch the forecast through the runtime service; the EMS
follows within seconds, without a restart. It is switched on only while
InfluxDB is; its place and settings are set in the Admin console or by name
with `emsctl set forecast.<name>` ([Settings by name](#settings-by-name)).
The forecast's API key is an installation value and stays in `config.json`.

```bash
python3 emsctl.py forecast          # today, tomorrow and the week
python3 emsctl.py forecast --json   # the status file as it is; {"enabled": false} while off
python3 emsctl.py forecast disable  # switch it off
```

```text
Forecast: ok, issued 2026-06-15 09:00, weather 2026-06-15 09:00
Today 2026-06-15: PV 8.2 kWh (7.0-9.1), load 7.5 kWh (6.0-9.0), level excellent
  battery full 12:00 (chance 92 %), surplus window 11:00-16:00, export window -
Tomorrow 2026-06-16: PV 2.0 kWh (1.0-3.0), load -, level poor
  ...
2026-06-17 (rough): PV 4.0 kWh (3.0-6.0), sky mixed, level fair
Weather data by Open-Meteo.com, CC BY 4.0, processed by the EMS
```

Without a status yet, or with a problem, the first lines say so
(`Forecast: location_missing`, `problem: forecast_weather_failed (weather_timeout)`).

## Schedule Commands

`emsctl schedule` lists, adds, changes and previews schedule rules; the running
EMS applies them. See [scheduler.md](scheduler.md#emsctl-schedule) for every
command and the `--repeat` syntax.

```bash
python3 emsctl.py schedule list
python3 emsctl.py schedule add --name "Evening socket" --device WR1 --action offgrid_socket \
    --value standard --from 18:00 --to 23:00 --end-value off --repeat weekdays
```

## Status

```bash
python3 emsctl.py status
```

With explicit paths:

```bash
python3 emsctl.py --config config.json status
python3 emsctl.py --runtime-state runtime-state.json status
python3 emsctl.py --runtime-state data/runtime-state.json status
```

`status` creates the configured runtime-state file when it is missing: from its
last good copy where there is one, from config defaults on a first start, and
not at all where the copy cannot be read
([runtime-state.md](technical/runtime-state.md#last-good-copy)). While the EMS runs, `device_settings` lists each device's
[settings](technical/runtime-state.md#device-settings) as the EMS last saw
them: `reported` on the inverter, `desired` as set.

## Settings by name

Every setting lives in one of two files
([settings-operation-store.md](developer/settings-operation-store.md)):
`config.json` holds the installation (meter, devices and their connections,
credentials, write gates, the power limits, ports and paths) and is read at the
next EMS start; `runtime-state.json` holds the operation, every value you change
while the EMS runs, taken at its next cycle. `settings`, `get` and `set` take a
setting by its name and know which file holds it:

```bash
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
```

A name follows the file that holds the value: `system.<name>`,
`system.output_control.<name>`, `winter.<name>`, `ac_charge_control.<name>`,
`battery_care.<name>`, `battery_full_charge_assist.<name>`, `forecast.<name>`
and `devices.<device>.<name>` for operating values, the path in `config.json` for an
installation value (`grid_meter.ip`, `devices.WR1.ip`, `dashboard.port`).

- `settings [prefix]` lists every operating value, or those whose name starts
  with `prefix`: its value, what `set` accepts and the shipped default. The list
  is the writer's whitelist itself (`ems/runtime_commands.py`), so a setting
  added there appears here without a second list. `--json` prints it for a
  script.
- `get <name>` shows one setting and the file that holds it, an operating value
  from the runtime state and an installation value from `config.json`. Secrets
  are redacted. For the total and a device's power it also names the limit
  above the operating value, which only `config.json` sets.
- `set <name> <value>` changes one operating value through the same command
  path and checks as the dashboard, the Admin console and the scheduler; the
  running EMS takes it at its next cycle. A switch takes `on` or `off`, months
  `11,12,1,2`, a time `HH:MM`, a device's AC charge power `max`, a device
  setting `unmanaged`, the forecast's place or broker `-` for none. A refused value changes nothing.
- `set` refuses an installation value and names the place in `config.json`
  that holds it: it takes effect only at the next start, so it is changed in
  that file or in the Admin console. `system.timezone` and `storage.live_dir`
  are the exceptions: `set` writes them into `config.json` by the Admin
  console's rules (`-` empties one: the host's zone, `live/` beside the runtime
  state), and they take effect at the next start; a live files directory
  outside `data/` is named, since the Admin console cannot read it there. A name that is
  neither is refused with the names close to it.

`settings` and `get` write nothing. `set` writes the runtime state the way the
other runtime commands do and creates it where it is missing. Two cases drop
the value, and `set` says so: a fresh setup's reset is pending, or the runtime
state was first written while `config.json` still held the template's
placeholders. The next EMS start, for a placeholder seed the first one without
placeholders, then builds the runtime state afresh from `config.json`; set the
value again after that start.

A device's runtime switch `devices.<device>.enabled` turns its control on or
off; `devices[].enabled` in `config.json` is a different setting, the device's
activation. A device switched off there is not read, shown or controlled,
whatever its runtime values say; `settings`, `get` and `set` name such a
device.

## System Commands

```bash
python3 emsctl.py system enable
python3 emsctl.py system disable
python3 emsctl.py system max-power 1600
python3 emsctl.py system loop-interval 5
python3 emsctl.py system min-output-limit 30
python3 emsctl.py system grid-target-discharge 10
python3 emsctl.py system grid-target-charge -10
```

`grid-target-discharge` and `grid-target-charge` set
`system.grid_target_discharge_w` and `system.grid_target_charge_w`, the meter
reading the regulation settles on while the battery discharges and while a
surplus charge runs: -200 to 200 W, import positive, export negative; `0` aims
for 0 W, as before. Neither starts a charge
([Grid target](technical/control-logic.md#grid-target)).

## Battery Care Commands

```bash
python3 emsctl.py battery-care status
python3 emsctl.py battery-care enable
python3 emsctl.py battery-care disable
python3 emsctl.py battery-care summer-full 3
python3 emsctl.py battery-care winter-full 4
python3 emsctl.py battery-care pv-only 1
python3 emsctl.py battery-care min-discharge 50
python3 emsctl.py battery-care pv-margin 20
python3 emsctl.py battery-care pv-margin-min 35
```

The values are SoC points above minSoc for
[battery care](technical/control-logic.md#battery-care): full power from
`summer-full` outside winter mode and from `winter-full` in it (`0` switches it
off for that season), PV only up to `pv-only`. `min-discharge` is in watts:
what a battery may discharge one point above PV only. Up to `pv-only` a battery
adds `pv-margin` percent of its PV on top of it, at least `pv-margin-min` watts
and never more than the PV itself.

## Frost Recorder Commands

```bash
python3 emsctl.py frost-recorder status
python3 emsctl.py frost-recorder enable
python3 emsctl.py frost-recorder disable
```

The [frost recorder](technical/storage.md#the-frost-trace) is on by default.
While on, it records while a battery is cold what the device reports and
every write the EMS sends it, for the support bundle. The switch is
`diagnostics.frost_recorder` in the runtime state, and the running EMS takes
it at its next report. Where it writes is `storage.frost_trace_location` in
`config.json` (`ram`, the default, `disk` or `path`), chosen in the Admin
console under **Settings → Storage** and read at each start. `status` also
names the file the recorder writes to (`frost_trace`): `path` without
`storage.frost_trace_dir` is `disk`.

## Full-Charge Assist Commands

```bash
python3 emsctl.py full-charge-assist status
python3 emsctl.py full-charge-assist enable
python3 emsctl.py full-charge-assist disable
```

The switch of the [full-charge assist](battery-full-charge-assist.md), taken in
the EMS's next cycle; its plan (interval, window, start charge, AC charge time,
power and mode) is set in the Admin console under **Features**, or by name:
`emsctl set battery_full_charge_assist.interval_days 21`
([Settings by name](#settings-by-name)).

## Removed HA Commands

The Home Assistant integration is removed, and with it `ha` and `ha-control`.
`emsctl.py ha enable` now ends with exit code 2 and `invalid choice: 'ha'`,
and changes nothing. An `ha` section an older release left in
`runtime-state.json` stays there unread (see
[runtime-state.md](technical/runtime-state.md#former-home-assistant-fields)).

## Winter Commands

```bash
python3 emsctl.py winter status
python3 emsctl.py winter enable
python3 emsctl.py winter disable
```

This toggles winter mode at runtime. The months, both reserves, the step and the
step hour are operating values too, taken at once: set them by name, for example
`emsctl set winter.months 11,12,1,2` or `emsctl set winter.winter_min_soc 40`
([Settings by name](#settings-by-name)). Only the per-class `winter.policies`
stay in `config.json`.

## Device Commands

```bash
python3 emsctl.py device WR1 enable
python3 emsctl.py device WR1 disable
python3 emsctl.py device WR1 max-power 800
python3 emsctl.py device WR1 pv-priority-factor 1.3
python3 emsctl.py device WR2 pv-priority-factor 0.7
python3 emsctl.py device WR1 offgrid off
python3 emsctl.py device WR1 offgrid eco
python3 emsctl.py device WR1 offgrid standard
python3 emsctl.py device WR1 light on|off|unmanaged
python3 emsctl.py device WR1 fan auto|1|2|off|unmanaged
python3 emsctl.py device WR1 buzzer on|off|unmanaged
python3 emsctl.py device WR1 auto-heat on|off|unmanaged
```

`light`, `fan`, `buzzer` and `auto-heat` are the inverter's own settings. The
EMS keeps one where you set it, on a local-API device whose model has the
setting and whose report carries it (on a SolarFlow 800 Pro 2: light and fan),
and leaves it to the device and the Zendure app after `unmanaged`. Details:
[Device settings](technical/runtime-state.md#device-settings).

`pv-priority-factor` adjusts the device's PV-first allocation weight at
runtime. Values above `1.0` increase the device's PV-first share, values below
`1.0` reduce it. The value is still limited by real PV availability, device
state, SOC logic, and configured power limits.

## Dashboard Auth Commands

Dashboard write mode is disabled until a local admin password is configured:

```bash
python3 emsctl.py dashboard set-password
python3 emsctl.py dashboard change-password
python3 emsctl.py dashboard disable-auth
python3 emsctl.py dashboard auth-status
```

Passwords are prompted without echo. The password file contains only
PBKDF2-SHA256 hash metadata and no plaintext password. `disable-auth` removes
the password file and makes dashboard write mode unavailable again. The same
file is the Admin Console password, so the Admin Console then offers
first-password setup to whoever opens it next; the command asks for
confirmation (`--yes` skips it in scripts).

Hidden password automation flags exist for tests and non-interactive automation
but are intentionally omitted from normal help. Do not use them for interactive
terminal sessions because shell history and process listings can expose command
arguments.

## Backup / Restore

Manual config and database backup/restore for moving a setup to another device
or recovering a broken installation without copying files by hand.

> For a beginner-friendly, step-by-step workflow (backup before an update,
> dry-run restore checks, full local restore order) see the
> [Backup and Restore Guide](technical/backup-restore.md). This page is the detailed
> command reference.

```bash
python3 emsctl.py backup                       # interactive menu
python3 emsctl.py backup create                # config backup
python3 emsctl.py backup create --type databases
python3 emsctl.py backup create --type influxdb
python3 emsctl.py backup create --compression-level 3
python3 emsctl.py backup inspect data/backups/ems-config-manual-2026-06-18-221500.tar.gz
python3 emsctl.py backup restore data/backups/ems-config-manual-2026-06-18-221500.tar.gz
python3 emsctl.py backup restore data/backups/ems-databases-manual-2026-06-18-221500.tar.gz
python3 emsctl.py backup restore data/backups/ems-influxdb-manual-2026-06-18-221500.tar.gz
python3 emsctl.py backup diff data/backups/ems-config-manual-2026-06-18-221500.tar.gz --file config.json
```

Backups are stored in `data/backups/` by default. Docker users see the same
folder on the host because `data/` is mounted into the container. Older
versions may have used `backup/`; existing archives there can still be restored
by passing the archive path.

The name says what a backup was made for: `manual` for one made by hand, the
default; `auto` for one a program made, as the Admin console's update does
with `backup create --verify --purpose auto` before it replaces the EMS;
`rollback` for the one a restore makes first. The Admin console's Cleanup
counts `auto` and `rollback` backups and keeps the newest of them; which
others it counts too is in
[Backup & restore in the Admin console](user/admin-backup-restore.md).

`python3 emsctl.py backup` (no action) opens a small menu:

```text
Backup / Restore
  [1] Create config backup
  [2] Create database backup
  [3] Create InfluxDB backup
  [4] Restore backup
  [5] Inspect backup
  [6] Exit
```

### What a config backup contains

A config backup is a sortable `tar.gz` archive written to `data/backups/`:

```text
data/backups/ems-config-manual-2026-06-18-221500.tar.gz
data/backups/ems-config-manual-2026-06-18-221500.tar.gz.enc   # password-protected
data/backups/ems-config-rollback-2026-06-18-222000.tar.gz     # auto rollback
data/backups/ems-config-auto-2026-06-18-223000.tar.gz         # before an update
```

Included files (when present and configured):

- `config.json`
- the runtime state (`storage.runtime_state_path`)
- dashboard auth/cert/key (`dashboard.auth_file`, `ssl_cert_file`, `ssl_key_file`)
- the bundled InfluxDB secret (`influxdb.secret_file`) — only when
  `influxdb.mode` is `bundled` **and** analytics is enabled or its data is
  still in `data/influxdb`
- the built-in MQTT broker's and the MQTT mapping's settings
  (`config/mqtt/broker.json`, `config/mqtt/mappings.json`) and Find devices'
  broker list (`config/discovery-connections.json`)
- the credential store (`config/secrets/`): its key and every saved MQTT
  password and token, restored as a whole by its key (see
  [backup-restore.md](technical/backup-restore.md#what-do-the-restore-questions-mean))

Every archive contains a `backup-manifest.json` with the backup format, type,
purpose, UTC timestamp, build metadata (git commit/branch/describe), contract
versions, and per-file sensitivity flags and SHA256 checksums.

> **Config backups may contain secrets.** `config.json`, the dashboard auth
> file, the dashboard TLS key, the InfluxDB secret and the credential store
> are flagged sensitive.
> The CLI prints a sensitive-data warning before creating a backup.

### What a database backup contains

`backup create --type databases` backs up the local SQLite databases into a
`tar.gz` archive written to `data/backups/`:

```text
data/backups/ems-databases-manual-2026-06-18-221500.tar.gz
data/backups/ems-databases-manual-2026-06-18-221500.tar.gz.enc   # password-protected
data/backups/ems-databases-rollback-2026-06-18-222000.tar.gz     # auto rollback
```

Included databases (only when present):

- `data/ems_dashboard.sqlite` (`storage.history_database_path`) — dashboard/history DB
- `data/ems_state.sqlite` (`storage.state_database_path`) —
  local EMS state (calibration / full-charge assist)

Each database is snapshotted with the SQLite online backup API into a temporary
staging directory before archiving, so the stored copy is internally consistent
even while the EMS is running — live files are never copied directly. Missing
databases do not fail the backup; they are recorded in the manifest as
`included: false`.

Database and InfluxDB backups may contain historical energy and runtime data —
not classic secrets such as passwords or tokens, but local usage history that
can reveal usage patterns. SQLite database files are flagged `privacy_relevant`
in the manifest (not `sensitive`). Use an encrypted backup if you want to
protect local usage history. The manifest records a `databases` list and an
`influxdb` block describing detected analytics.

> **InfluxDB data is not part of a database backup.** A database backup covers
> the local SQLite files only. When InfluxDB analytics is enabled (bundled or
> external) the CLI notes that InfluxDB data is detected but not in this archive,
> and the manifest records it as
> `{"included": false, "reason": "use_influxdb_backup_type"}`. Use
> `backup create --type influxdb` (below) to back up bundled InfluxDB data.

### What an InfluxDB backup contains

`backup create --type influxdb` backs up the **bundled** InfluxDB analytics data
using the official `influx backup` CLI, then packages the output into a `tar.gz`
archive written to `data/backups/`. Docker users run the command inside the
`ems` container (the CLI ships in the image and talks to the bundled InfluxDB
over the Docker network — no Docker socket required); native users run it from
the repo, where it drives the bundled `ems-influxdb` container via
`docker compose`:

```text
data/backups/ems-influxdb-manual-2026-06-18-221500.tar.gz
data/backups/ems-influxdb-manual-2026-06-18-221500.tar.gz.enc    # password-protected
data/backups/ems-influxdb-rollback-2026-06-18-222000.tar.gz      # auto rollback
```

The archive contains `backup-manifest.json` plus an `influxdb/` directory with
the official backup output (KV/SQL store and bucket data). The live
`data/influxdb` bind mount is **never** copied directly. The manifest records an
`influxdb` block:

```json
"influxdb": {
  "included": true,
  "mode": "bundled",
  "service": "influxdb",
  "container_name": "ems-influxdb",
  "org": "ems",
  "bucket_prefix": "ems",
  "backup_method": "influx backup",
  "data_dir": "data/influxdb"
}
```

What is **included**: all InfluxDB buckets, tasks and history captured by the
official backup, packaged with checksums. What is **not** included: config,
SQLite databases, and any external InfluxDB (use your provider's backup tool).

Supported modes:

- **Bundled** (`influxdb.enabled: true`, `influxdb.mode: bundled`) — supported.
  Requires Docker/Compose and a usable token (`influxdb.token`, the
  `influxdb.token_env` variable, or the generated `deploy/docker/influxdb.env`).
  The container is started if it is not already running.
- **External** (`influxdb.mode: external`) — rejected with a clear message; use
  your external InfluxDB backup strategy.
- **Disabled** — backed up while `data/influxdb` still holds data and the
  bundled InfluxDB still runs (analytics may be off only for a while). Stopped,
  or without data, there is nothing to read and the command is a no-op. A
  restore needs analytics switched on again first.

> InfluxDB backups may contain historical energy and runtime data and InfluxDB
> metadata. The CLI offers optional password protection (same `.tar.gz.enc`
> format as config/database backups). Tokens are never embedded in the archive
> or the manifest, and the admin token is passed to the container via its
> environment, never on the command line.

### Unique archive names (no silent overwrite)

Backup archives are timestamped to the second. If two backups of the same type
and purpose land in the same second, the second one is written to a unique
`...-2`, `...-3`, … name instead of overwriting the first. The archive is built
into a temporary file and atomically linked into place, so an existing backup is
never silently clobbered and no partial archive is left behind on failure.

```text
ems-config-manual-2026-06-20-120000.tar.gz
ems-config-manual-2026-06-20-120000-2.tar.gz
ems-config-manual-2026-06-20-120000.tar.gz.enc
ems-config-manual-2026-06-20-120000-2.tar.gz.enc
```

### Symlinks

A backup source file that is a symlink is **rejected** with a clear error
(`Refusing to back up symlink path: <path>`) and no partial archive is written.
On restore, only regular-file manifest entries are accepted; a crafted archive
whose member is a symlink is rejected.

### Optional password protection (streaming encryption)

Manual backups can be encrypted into a `.tar.gz.enc` file:

```bash
python3 emsctl.py backup create --password
python3 emsctl.py backup create --type config --password --encryption aes-256-gcm
python3 emsctl.py backup create --type influxdb --password --chunk-size 4M --kdf-iterations 300000
```

New encrypted backups use a versioned **streaming** format (format version 2):
the archive is encrypted in independently authenticated chunks, so neither
encryption nor decryption ever loads the whole archive into memory — suitable
for larger InfluxDB backups on a Raspberry Pi 4.

- Default algorithm: **ChaCha20-Poly1305** (fast on ARM hardware without AES
  acceleration). Optional: **AES-256-GCM** (`--encryption aes-256-gcm`).
- KDF: **PBKDF2-HMAC-SHA256**, default 300000 iterations (`--kdf-iterations`).
- Default chunk size: **4 MiB** (`--chunk-size`, accepts e.g. `4M`/`512K`/bytes).
- All parameters (algorithm, KDF, iterations, chunk size, salt, base nonce) are
  stored in a self-describing header, so restore auto-detects the algorithm.

Each chunk binds the format version, algorithm, chunk index and final-chunk
marker as authenticated data, so a wrong password, modified ciphertext, a
truncated file, reordered chunks, and unsupported algorithms/versions all fail
cleanly. The encrypted header and per-chunk metadata are bounds-checked before
any decryption, so a malformed or hostile `.enc` file is rejected with a
backup-format error before any restored file is written. Invalid `--encryption`,
`--chunk-size`, `--kdf-iterations` or `--compression-level` values are rejected
with a clear message (no traceback) and no partial archive.

**Older formats:** the whole-file Fernet encrypted backups of releases before
v0.7 (format version 1) are no longer restorable since v0.11.0; restore
refuses them as an unsupported version, without deriving a key from the
password.

The password is entered twice, **never stored**, and never logged. Restoring or
inspecting an encrypted backup prompts for the password; a wrong password aborts
cleanly. In non-interactive mode an encrypted restore fails with a clear message.

### Restore

```bash
python3 emsctl.py backup restore data/backups/ems-config-manual-2026-06-18-221500.tar.gz
python3 emsctl.py backup restore data/backups/...tar.gz --on-conflict keep --no-rollback
python3 emsctl.py backup restore data/backups/...tar.gz --dry-run
```

Restore detects the backup type from its manifest. Config and database backups
follow the file-restore flow below; InfluxDB backups follow the dedicated
replace flow described in [Restoring an InfluxDB backup](#restoring-an-influxdb-backup).
Interactive restore first asks whether to create a
rollback backup (`backup_purpose=rollback`, matching the backup type). When you
choose to create one, the CLI then asks whether to **password-protect the
rollback backup**:

```text
Create rollback backup before restore? [y/n/a]
Rollback backup may contain sensitive data.
Protect rollback backup with password? [y/n/a]
Enter rollback backup password:
Repeat rollback backup password:
```

The rollback password is **independent of the source backup password** and is
never reused automatically — you may restore an encrypted backup while keeping
an unencrypted rollback, or the reverse. A password-protected rollback is
written as `...-rollback-....tar.gz.enc`; an unprotected one stays a plain
`.tar.gz`. If the two rollback passwords do not match the restore aborts and **no
partial rollback archive is created**; if rollback creation fails the restore
does not start. In non-interactive mode the rollback (when requested) is created
unencrypted — the CLI never silently produces an encrypted rollback.

After the rollback step, restore continues. For each existing file that differs
you can keep the current file, replace it with the backup version, show a
unified diff (binary databases report that no diff is shown), or abort.
Identical files are skipped silently. Because a database backup stores a
re-serialized SQLite snapshot, restoring over an unchanged database is normally
reported as a conflict; existing database files are never overwritten without
explicit confirmation or an explicit `--on-conflict replace`. After a database
restore the CLI notes that InfluxDB data was not part of the backup.

Non-interactive options:

- `--on-conflict abort|keep|replace` (default for scripts: `abort`)
- `--rollback` / `--no-rollback`
- `--dry-run` — show the plan without writing

`--dry-run` is conflict-safe: it reports a plan for every file and **never**
writes files, creates rollback archives, requires conflict decisions, or aborts
just because a target file differs. Each file is reported with an explicit
action — `would_restore_new`, `would_replace_conflict`, `would_skip_identical`
(and `would_restore_influxdb` for an InfluxDB backup). Validation still runs in
dry-run: archive structure and manifest checksums are checked, and path
traversal, unsafe entries, corrupted backups, wrong passwords and unsupported
formats still fail.

Restore is safe by construction: only files listed in `backup-manifest.json`
are restored, archive entries with absolute paths or `..` traversal are
rejected, and every file's SHA256 is validated before it is written.

After a successful config/database restore the CLI recommends:

```text
  python3 emsctl.py diagnose --deep
```

### Restoring an InfluxDB backup

Restoring an `ems-influxdb-*` archive uses the official `influx restore --full`
mechanism inside the bundled container, which **replaces all bundled InfluxDB
data** (KV/SQL store and every bucket). It is intentionally conservative:

```text
InfluxDB restore can replace existing bundled analytics data.
Create rollback InfluxDB backup before restore?   [y/n/a]
Protect rollback backup with password?            [y/n/a]
Restore strategy: [r] replace existing bundled InfluxDB data / [a] abort
```

- Only **bundled** mode is restorable; external mode is rejected.
- An encrypted source archive prompts for its password.
- A rollback InfluxDB backup can be created first, and can itself be encrypted.
  If rollback creation fails, the restore does not start (unless you chose no
  rollback).
- The MVP supports **replace-style restore only** — no merge of buckets, tasks
  or history. Non-interactive restores must pass `--on-conflict replace` to
  confirm the destructive replace.
- `--full` restores InfluxDB metadata (org, buckets, users, tokens, dashboards)
  **and** time-series data. Restoring a backup taken from the *same* bundled
  instance keeps `deploy/docker/influxdb.env` in sync; restoring one from a
  different instance may require updating the token.

After an InfluxDB restore the CLI recommends:

```text
  python3 emsctl.py influx status
  python3 emsctl.py diagnose --deep
```

### Recommended restore order (moving / recovering a setup)

Because `influx restore --full` replaces InfluxDB org/buckets/users/tokens as
well as history, restore in this order so the bundled token and config agree:

1. **Restore the config backup first** (`ems-config-...`) — brings back
   `config.json` and the bundled InfluxDB secret (`deploy/docker/influxdb.env`).
2. **Verify** the bundled InfluxDB secret/config files are present (the env file
   exists and `config.json` has `influxdb.enabled: true`, `mode: bundled`).
3. **Restore the InfluxDB backup** (`ems-influxdb-...`) — replace-style restore
   of analytics history (bundled mode only; external mode is not supported).
4. **Verify**:

   ```bash
   python3 emsctl.py influx status
   python3 emsctl.py diagnose --deep
   ```

Restore a database backup (`ems-databases-...`) at any point in this sequence;
it is independent of the InfluxDB data. A rollback backup before the InfluxDB
restore is strongly recommended, and encrypted source backups prompt for the
restore password.

## Validation

The CLI rejects invalid input without changing the file. It goes through the
same command path as the dashboard (`ems/runtime_commands.py`, see
[runtime-state.md](technical/runtime-state.md#one-command-path)), so both tools
accept exactly the same values:

- unknown device
- a watt value that is not a whole number, is negative, or exceeds its limit:
  `system max-power` up to `system.max_total_power_limit` (else
  `system.max_total_power`), `device ... max-power` up to the device's
  configured `max_power` (where that is missing or not a positive number,
  `system.max_device_power`, else the EMS default of 800 W, as the EMS caps
  such a device),
  `ac-charge-power` up to 5000 W, or `max` for the device's maximum
- `loop-interval` outside 1–3600 seconds
- `pv-priority-factor` outside 0.01–100
- invalid offgrid value; allowed values are `off`, `eco`, and `standard`
- `ac-mode input` or `ac-charge-power` for a device controlled over MQTT: the
  EMS cannot switch the AC mode over MQTT, so the role would only stop output
  regulation
- invalid runtime-state JSON
- unknown command
- dashboard password confirmation mismatch
- wrong dashboard current password

Examples:

```bash
python3 emsctl.py device UNKNOWN disable
python3 emsctl.py system max-power -1
python3 emsctl.py device WR1 pv-priority-factor 0
python3 emsctl.py device WR1 offgrid maybe
```

## Atomic Writes

The CLI writes via a temporary file and atomic rename:

```text
data/runtime-state.json.<pid>.tmp -> data/runtime-state.json
```

The EMS never reads a half-written file, so editing while it runs is safe.
Every writer (emsctl and the dashboard) re-reads the file before it changes a
value, so a change made by one of them is kept by
the next. There is no lock across processes, though: two writers that save
within the same fraction of a second can still lose one change. Check with
`python3 emsctl.py status` when you script several writers at once.

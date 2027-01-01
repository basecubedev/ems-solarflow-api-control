# Configuration Guide

> **Video:** [What You Can Configure](https://www.youtube.com/watch?v=Ymdq613eGAA)

The EMS uses one static installation config. With the recommended Docker setup,
the file is:

```text
config/config.json
```

On first Docker start, the container creates that file from the versioned
template if it does not exist. Existing Docker configs are not overwritten.

New native/developer setups use the same standard layout:

```text
config/config.json
```

You can also pass an explicit path with `--config`.

For native/manual setups, create the config from the versioned template:

```bash
mkdir -p config data
cp config/config.template.json config/config.json
```

Older native checkouts may still have a root `config.json`. v0.11.0 reads only
`config/config.json`: the next EMS start that names no config file moves the
root file there; until then emsctl and `emsctl diagnose` read the waiting file
where it is, name it, and move nothing. See [Config Layout](../user/config-layout.md).

`config.json` and `config/config.json` are local and ignored by Git. Do not
commit real tokens or passwords, Zendure serial numbers, or local IP
addresses.

## Quick Start

1. Start Docker once so it creates `config/config.json`, or copy
   `config/config.template.json` to `config/config.json` for native Python.
2. Configure the real grid meter IP.
3. Configure one or more real Zendure device IPs and serial numbers.
4. Review power, SOC, battery, and PV limits for the installation.
5. Optionally run `docker compose exec ems python3 emsctl.py config init`
   (Docker) or `python3 emsctl.py config init` (native Python) for guided
   setup.
6. Optionally set `dry_run=true` for a no-write validation run.
7. Run diagnostics.
8. Monitor the first live run before unattended operation.

The template profile is intended for normal standalone live control after real
local values are configured and installation limits are reviewed:
`dry_run=false`, `allow_hardware_writes=true`, and
`allow_state_reconciliation_writes=true`.

If required placeholders are still present, EMS forces safe mode: control
disabled, dry-run enabled, and hardware writes blocked. This prevents an
untouched template from writing to hardware. A device switched off in the
config (`devices[].enabled` false) is not checked, since the EMS never reads
it: an installation that only such a device kept in safe mode writes after an
update to a release after v0.11.0, without a config change. That start builds
the runtime state afresh from the config, as for a new installation, so
operating values the dashboard or `emsctl` set during safe mode are not kept
([Runtime state](runtime-state.md)).

Docker:

```bash
docker compose exec ems python3 emsctl.py diagnose
```

Native Python:

```bash
python3 emsctl.py diagnose
```

Safe first checks:

```bash
python3 -B ems-solarflow-api-control.py --simulate --max-cycles 1
python3 -B ems-solarflow-api-control.py --preflight --dry-run
python3 -B ems-solarflow-api-control.py --dry-run --once
```

## Updating config.json After Upgrades

New releases may add config keys. EMS keeps older configs running by filling a
missing key in memory with the template's value, the default the Admin console
and this documentation show. Three keys keep a value of their own when
missing: without `system.dry_run` the EMS runs as a dry run, without
`system.allow_state_reconciliation_writes` it writes no device state, and
without `storage.runtime_state_path` it keeps the runtime state in
`data/runtime-state.json`, as the template names it. A release before v0.11.0
kept it in `runtime-state.json` in the installation folder; the first live
start moves it, see [runtime-state.md](runtime-state.md#runtime-state-in-data).
Normal startup does not add the keys to `config.json`; it writes the
file only to refresh [old defaults](#old-defaults).

To review missing keys:

```bash
python3 emsctl.py config upgrade --dry-run
```

Inside Docker:

```bash
docker compose exec ems python3 emsctl.py config upgrade --dry-run
```

To update `config.json` interactively:

```bash
python3 emsctl.py config upgrade
```

Inside Docker:

```bash
docker compose exec ems python3 emsctl.py config upgrade
```

The upgrade command uses `config.template.json` as the source for missing
user-facing config defaults and explanatory `_comment*` keys. A dry-run also
reports how many existing template-managed comments differ from the current
template. It never adds a sample device or a device `ip`/`sn`. A config with
no `grid_meter` block receives the template's, whose address is a placeholder,
so EMS stays in safe mode until a real meter is entered.

Before writing normal upgrade changes, EMS asks whether to create a normal
config backup with the existing backup tool. Backups are stored in
`data/backups/` by default.

After a successful interactive upgrade, EMS may offer to refresh explanatory
comments from the current template. This optional refresh updates only exact
template-managed `_comment*` paths. It does not change configuration values or
unknown user keys. If you accept the refresh and no upgrade backup was already
created, EMS creates a normal config backup before writing the comment changes.

For automation:

```bash
python3 emsctl.py config upgrade --yes --backup
python3 emsctl.py config upgrade --yes --no-backup
```

`--yes` remains non-interactive: it applies the normal upgrade according to the
selected backup policy, does not ask about comment refresh, and does not refresh
existing comments.

### Old Defaults

Some defaults turned out not to be good, and a later release replaced them:
`system.loop_interval` 3 is 5 now, `ac_charge_control.max_total_charge_power_w`
1200 is no limit, battery care's 5, 10 and 0 points are 3, 4 and 1, the load
filter (`system.output_control.filter_enabled`) is off, and so is the
per-device ramp (`system.output_control.device_ramp_enabled`); the AC charge's
hysteresis 50 is 115 beside the start threshold 150 it shipped with, so a charge
ends at 35 W of surplus left instead of 100 W (revision 6; a start threshold or
hysteresis tuned by hand stays), and the standby floor `system.min_output_limit`
10 is 35 W again (revision 8; a floor of 10 set by hand moves too). A value
in `config.json` that still equals such an old default was most likely never
changed by hand, so the EMS moves it to today's default once:

- At start, unless `config_upgrade.on_startup` is `disabled`, and in `check`
  mode too; not in a simulation, replay, self-test, preflight or dry run
  (`--dry-run`, `system.dry_run`, `system.simulation_mode`, or setup
  placeholders still in the config). Before it changes a value it makes a backup as an auto-upgrade
  does, and the log names each value (`Config defaults refreshed`). The config
  then records `config_defaults_revision`, so a value set afterwards stays, an
  old default among them; a config with nothing to change only records it.
  The file keeps its key order and blank lines, the revision goes beside
  `config_schema_version`; values are written in the EMS's own JSON style.
- A value set to exactly an old default before that cannot be told apart and
  moves too; set it again afterwards.
- When the template or the backup fails, the EMS logs a warning and starts
  with the file as it was. A `config.json` it may not write it only notes
  (INFO), without a backup, since check mode never wrote before; the values
  stay until it can. A file something else writes while the EMS starts stays
  as written, and the refresh waits for the next start.
- `config upgrade` lists the same values under **Refresh defaults**, the
  dashboard's Maintenance page under **Old defaults moved to today's**. The
  Admin's Guided Upgrade leaves them to the EMS start, so its "add missing
  keys" adds keys only.
- Only tuning values are refreshed: never a switch, a write gate, a path or an
  address, nor `system.min_output_limit` 0, which turns the standby floor off
  and is as likely chosen. Two switches are moved, on the owner's decision
  (2026-11-23 and 2026-11-27). The per-device ramp, which the template switched
  on for every installation, is switched off while the total's ramp is on and
  the device ramp's own limits are the template's (400 and 200). The load
  filter is switched off where it is still as a release shipped it: on with a
  window of 2 and an EMA of 0.85 (up to v0.10.7, defaults revision 2), or on
  with a window of 1 and an EMA of 1.0, which pass every reading unchanged
  (v0.10.8 to v0.10.10, revision 5); the second also takes 2 and 0.85, the
  settings for whoever switches it on again. A pass-through in a file from
  before v0.10.8, and a filter switched on with 2 and 0.85 on v0.10.8 or
  later, were set by hand and stay. A first release's 3 and 0.65, or 250 and
  400, count as the template's only in a file the refresh moves them in; set
  later, they were set by hand. A setting tuned by hand stays as it is, and so
  does a switch set again after the refresh. The refresh writes no filter
  setting the file leaves out (an `apply` start adds it at today's value): it
  follows today's default (off, a window of 2, an EMA of 0.85), so a filter
  tuned with only some of its settings in the file keeps those and takes
  today's for the rest; write all three to keep one exactly. A config that
  tunes the window or the EMA but leaves `filter_enabled` out ran the filter
  on before v0.11.0 and runs it off now; write `"filter_enabled": true` to
  keep it. The 1200 W charge limit and battery
  care's first points, PV-only 0 among them, are refreshed on the owner's decision. The
  limit is cleared (null) rather than set to 0: both mean no limit now, but a
  release before 2026-11-13 reads 0 as no charging at all and null as its own
  1200 W, so going back to it keeps charging. `ems/retired_defaults.py` lists
  them with the releases that shipped each.
- v0.11.0 cannot be rolled back to a v0.10 release. Releases before v0.10.8
  start an AC charge from a surplus only out of the night/min-SoC idle while
  the load filter is switched off, which is why v0.10.8 to v0.10.10 shipped it
  on as a pass-through.
- Restoring the backup taken before the refresh brings the old values back,
  and the next start refreshes them again; to keep one, set it again after
  the refresh. A `config.template.json` older than the EMS, such as one a
  checkout left beside a newer image, refreshes nothing and records nothing.
- Runtime values still at an old default follow the config's once it records
  the revision, see [runtime-state.md](runtime-state.md#old-defaults).
- The Admin's **Settings & devices → Customized** lists every setting that
  differs from today's defaults, connections and values that describe the
  installation aside: an old default the refresh has not moved among them,
  and every tuned one it keeps; see
  [Maintenance](../user/admin/maintenance.md#3--change-settings).

### Switches Written As Text

A switch is `true` or `false`. One written as text, such as
`"allow_hardware_writes": "false"`, is read by the EMS differently from how it
looks, and the Admin console shows what the file says (a device's `enabled`
excepted, below). So the EMS writes such
a switch as the value it already read from it, at a live start once the
old-defaults refresh above has recorded its revision, behind the same backup,
and logs each one as a warning (`Config switches written as text were
rewritten`). The refresh tells a switch set by hand from one left as shipped by
its type too, so it has to come first. The EMS then does exactly what it did
before:

- A control flag (`system.enabled`, `dry_run`, `simulation_mode`,
  `reconcile_smart_mode` and the four write gates) holding anything but
  `true` or `false`, `null` included, is written on its blocking side, the
  side the EMS read it on. A text `simulation_mode` also forced a dry run, so
  `system.dry_run` is written `true` with it.
- A device's `enabled` holding anything but `true`, `false` or `null` is
  written `false`: the EMS builds a device only for `true` or no value, so it
  ran without that device. The Admin console reads `enabled` the same way, so
  a device stored as `"true"` or `1` shows as switched off there too.
- One of the other switches outside the device and grid-meter entries that the
  EMS reads by their words (`ems/spelled_switches.py` lists them) is written
  when it holds a word all its EMS readers agree on — `true`/`false`,
  `yes`/`no`, `on`/`off`, `1`/`0` in any case — or the number 0 or 1.
  `emsctl diagnose` and parts of the Admin read some of them by their truth
  instead, so where they showed a text `"false"` as on, they show off after
  the rewrite, as the EMS ran it.
- Anything else stays as written: another word or value, and
  `zendure_mqtt.tls` and `tls_insecure`, which the EMS refuses unless they are
  `true` or `false` (it then reports the broker and starts no MQTT control
  device), so the operator decides them. A switch a later release adds stays
  as written until that release places it.
- A start that runs dry because of such a switch, like a test start, writes
  nothing; the startup warning names the switch to write as `true` or `false`.

After upgrading:

Docker:

```bash
docker compose exec ems python3 emsctl.py diagnose --deep
```

Native Python:

```bash
python3 emsctl.py diagnose --deep
```

`config.template.json` contains the defaults users adopt into `config.json`.
Runtime fallback defaults are a separate safety net so old or incomplete
configs can still start safely. The `config_schema_version` value tracks config
compatibility, not the application version.

## Config vs Runtime-State

Every setting lives in one of the two files, split by kind
(design: [settings-operation-store.md](../developer/settings-operation-store.md)).

`config.json` is the installation, written by the Admin save with a backup and
taken at the next start: the grid meter, devices and their connections,
credentials, write gates, the safety caps (`system.max_total_power`,
`system.max_total_power_limit`, each device's `max_power`), ports, paths and
every feature setting that still needs a restart.

`data/runtime-state.json` is the operation, written by one service
(`ems.runtime_commands`) for the dashboard, the Admin, `emsctl` and the
scheduler, and taken at once:

- `system.enabled`, `loop_interval`, `min_output_limit`,
  `grid_target_charge_w`, `grid_target_discharge_w`
- `winter.enabled`, `ac_charge_control.enabled`
- `winter.months`, `summer_min_soc`, `winter_min_soc`, `ramp_step_percent`,
  `adjust_hour`
- `diagnostics.frost_recorder`
- `battery_care.enabled`, `min_discharge_w`, `pv_margin_min_w`,
  `pv_margin_percent`, `pv_only_points`, `summer_full_points`,
  `winter_full_points`
- the control tuning: `system.deadband`, `redistribute_clamped_power`,
  `pv_kwp_weighting`, `battery_kwh_weighting`, the four
  `pv_charge_balance_*` values, `soc_reconcile_interval` and every key of
  `system.output_control`
- the AC charging thresholds, every key of `ac_charge_control` but the limits
  `max_total_charge_power_w`, `surplus_export_limit_w` and
  `surplus_export_limit_seconds`, which stay in `config.json`
- per device: `pv_priority_factor`, `ac_charge_enabled`,
  `ac_discharge_enabled`, `offgrid_socket_mode`, control on or off
  (`enabled`), the AC role and AC charge power, and the device settings
- the operating power below each cap: `system.max_total_power` and a
  device's `max_power`

A device's activation, `devices[].enabled` in `config.json`, is a different
setting from its control switch in the runtime state: a device switched off in
`config.json` is not read, shown or controlled.

An inverter reached over several connections (Local API and MQTT, for
example) may have one `devices[]` entry per connection, each naming its serial,
with at most one of them enabled: the others keep their connection switched
off, so it can be switched back without setting it up again. Two enabled
entries for one inverter are refused. The Admin console keeps such an entry when
a connection is switched (*Keep the current one switched off*), named after the
inverter and the connection, and switching one on moves the inverter's name and
values to it while the one in use goes off, named after its own connection.

An operating value written into `config.json` by hand, by an older release or
by `emsctl config init` (control on or off, the minimum output limit and
winter mode, which it asks about) is a starting value. The EMS creates the runtime-state
file at its first start from them, and a live start that may write
`config.json` (not dry-run, not simulation or replay, config upgrade not
`disabled`, old defaults refreshed) moves each value the runtime state holds
out of `config.json`, behind the upgrade backup, and logs "Operating values
moved". A value the file held differently from the running one is not taken:
the running value stays, and the log names both, at the first move as
information (the dashboard's changes never reached the file before), after it
as a warning, since only a hand edit puts one there. A switched-off device has a runtime entry like a running one and
loses them too; a device without one (never run, or read over MQTT without
control) keeps its values in its entry. Nothing moves when the
runtime-state file cannot be read or `config.json` changed since the start
read it. The config upgrade never adds an operating value back and `diagnose`
does not miss one.
A deleted or unreadable runtime-state file comes back from its last good copy
(`runtime-state.json.last-good`); where that copy cannot be read, or an
unreadable file has none, the EMS starts with control off and logs
`runtime_state_unusable`
([runtime-state.md](runtime-state.md#last-good-copy)). Do not delete it to
reset values.

## Former Home Assistant Section

The Home Assistant integration (status publishing and helper control) is
removed, and with it the `ha` section and the `--no-ha` start option. An `ha`
section left in an existing `config.json` is ignored, whatever its content: the
EMS loads and starts as it would without it, and an enabled section with a
placeholder token no longer holds the EMS in safe mode. Neither the startup
config upgrade, `emsctl config upgrade` nor an Admin **Save and apply** adds or
drops it, so a rollback to a release that still had the integration finds it as
it was. A token in it stays a secret: diagnose, the support bundle and the
Admin redact it like any other. Delete the section by hand once no rollback is
planned. The former grid-meter type `ha`, which had no reader, is an unknown
type now.

## System Settings

`system.enabled` is the EMS's control switch, an operating value (see
[Config vs Runtime-State](#config-vs-runtime-state)); a value here seeds the
runtime state only where it holds none yet, otherwise the next live start
keeps the running value and warns that this one was not taken.

`system.dry_run` calculates targets but blocks Zendure hardware writes. The
template value is `false` for normal standalone control after required
placeholders are replaced. Set it to `true` for a manual no-write validation
run.

`system.simulation_mode` runs without real hardware. Most users should keep it
`false` and use `--simulate` from the command line when needed.

`system.allow_hardware_writes` allows Zendure `/properties/write` calls when
`dry_run=false`. The template value is `true` so normal `outputLimit` control
works after local device and grid meter configuration. Required placeholders
still force safe mode and block writes.

`system.allow_state_reconciliation_writes` allows SOC and mode reconciliation
writes. The template value is `true` because this is part of the default
regulation profile after local device limits and SOC limits have been reviewed.
Required placeholders still force safe mode and block these writes.

Runtime AC mode intent is evaluated during the control loop. `acMode` is
written only when the device reports a known mode (`1` or `2`) that differs
from the desired one, or for an AC role the operator set in runtime state
(`emsctl device WR1 ac-mode output`, the dashboard): a report without `acMode`
is an unknown mode, not `0`. The former `system.reconcile_ac_mode_on_start` key
no longer exists; one left in an existing `config.json` is ignored, whatever its
value.

Runtime AC charge power is not a static device config value. Set it through
runtime-state, for example with `python3 emsctl.py device WR1 ac-charge-power
200`. The controller applies it as `inputLimit` on the next loop only while the
device runtime role is `ac_input`; in `ac_output` mode the stored value is
ignored for hardware writes. Without one, or after `ac-charge-power max`, an
`ac_input` role charges at the device's maximum; `0` parks it in AC input.

`system.reconcile_smart_mode` allows smart mode reconciliation and is required
for the intended Zendure runtime/RAM mode behavior. A device whose report
carries no `smartMode` is not written one (`unknown_state_field`).

`system.timezone` names the zone the EMS keeps its hours in: schedules, the
winter step hour, the full-charge assist's `force_time`, the night logic and
the forecast's days, such as `Europe/Berlin`. Empty (the default), the EMS
takes the host's zone: a native EMS has it as its own, and under Docker the
Admin console reads it from the host as it starts and leaves it in
`data/host-timezone`. Without either, `TZ` and `/etc/localtime` decide as
before, and the dashboard's Overview names the browser's zone while that
leaves the EMS on UTC. It takes effect at the next start; set it in the Admin
console, with `emsctl set system.timezone Europe/Berlin` (`-` empties it) or in
`emsctl config init`. `event=time_zone` names the zone in use and where it
came from (`setting`, `host` or `environment`).

`system.max_total_power` is the default maximum combined EMS target in watts
(Admin label: **Maximum system output**). New configurations default to 800 W.

`system.max_device_power` is the default per-device maximum in watts.

`system.deadband` is the per-device write-suppression deadband in watts (Admin
label: **Device deadband**). EMS skips sending a new `outputLimit` to a device
while the new target is within this many watts of the value the device already
holds; it is distinct from `system.output_control.target_deadband_w`, which acts
on the total system target. New configurations default to 2 W.

`storage.runtime_state_path` is the path to the runtime state, the only home of
the operating settings (see [Config vs Runtime-State](#config-vs-runtime-state)). The
default for new generated configs is `data/runtime-state.json`. Older
root-level `runtime-state.json` files from previous setups are no longer
required after switching to `data/runtime-state.json` and may be removed
manually. It is one of the write targets of the `storage` section, with the
live files, the dashboard history and the EMS state database
([storage.md](storage.md)); a config that still names it as
`system.runtime_state_path` runs that, and the config upgrade moves it.

`system.min_output_limit` is the default runtime minimum `outputLimit` while EMS
is enabled. It also defines the standby total used when positive house load is
present but no active online device has export capacity, and the standby/wakeup
value used by strict night/minSoc idle. Use `0` to disable this floor and the
idle parking behavior. [Battery care](control-logic.md#battery-care) can hold
a battery below this floor.

`system.grid_target_discharge_w` and `system.grid_target_charge_w` (-200 to
200 W, default 0 each) are the default runtime grid targets, the meter reading
the regulation settles on while the battery discharges and while a surplus
charge runs, in watts: import positive, export negative. 0 aims for 0 W. A
discharge target of a few watts of import is a margin so the battery does not
feed the grid; a charge target of a few watts of export, such as `-10`, is a
margin so the battery does not charge from the grid. Surplus charging still
starts and ends on the surplus itself, so no target starts a charge; a charge
target with more export than the stop threshold raises the stop threshold to
that export and the start threshold with it
([Grid target](control-logic.md#grid-target)). A release before them ignores
the keys and aims for 0 W.

`battery_care` (Admin: **Battery care**, on by default) discharges a battery
gently close to its minSoc: up to `pv_only_points` (default `1`) above its
minSoc the device keeps its PV and its battery adds only a margin,
`pv_margin_percent` (default `20` %) of the PV, at least `pv_margin_min_w`
(default `35` W) and never more than the PV itself, so nothing without PV; from
there its battery share grows with the square of the distance until the full
point,
`summer_full_points` (default `3`) outside winter mode and `winter_full_points`
(default `4`) while winter mode is in effect; `0` switches it off for that
season. One point past `pv_only_points` a battery may give `min_discharge_w`
(default `50` W; `0` leaves that point its PV and margin), and from there its share
grows to full power. These are ceilings: a house that needs less from the
battery gets less. With minSoc 40 an 800 W device may add the PV margin to its
PV at 41 % (35 W at 100 W of PV, nothing at night), 50 W at 42 %, and may
deliver full power from 43 % in summer; in winter it may add 50 W at 42 % and
238 W at 43 % to its PV, and full power from 44 %. A battery without PV of its own that has reached its minSoc
rests until it has taken 30 Wh of charge since then. See
[control-logic.md](control-logic.md#battery-care).

`system.loop_interval` is the control loop interval in seconds (Admin label:
**Loop interval**). New configurations default to 5 seconds. Keep that default
for Zendure Cloud MQTT control: a live SolarFlow 800 Pro 2 measurement observed
a 2.886 s median and 3.012 s p95 from MQTT publish to confirmed device
telemetry. A 3 s loop therefore has effectively no cloud-latency margin, whereas
5 s leaves useful headroom for normal jitter. This interval is the time between
EMS decisions; a load change can wait up to one additional interval before its
command is published, and filtering or ramp limits may intentionally spread the
final target over several cycles. See the
[live Cloud MQTT latency measurement](zendure-mqtt-power-control.md#live-cloud-latency-measurement)
for the measurement definition, complete statistics and limitations.

`system.redistribute_clamped_power` redistributes target power when one device
is clamped by limits.

`system.pv_kwp_weighting` weights PV-first distribution by configured PV size.

`system.pv_charge_balance_enabled` enables a PV-first charge balancing bias.
When total PV can cover the requested output, devices with higher SOC receive
more PV-first output weight so lower-SOC devices can keep more local PV for
charging. It is a preference, not a reason to draw from the grid: what neither
the PV-first share nor a battery top-up covers, because the fuller batteries sit
at their minSoc or the full-charge assist holds them, comes from the PV the
bias kept back.

In PV-first mode, devices that are full or charge-inhibited are prioritized for
AC output up to their available PV and device limits. This helps Zendure systems
use PV from a full battery directly in the house while batteries with charge
headroom keep more PV for charging. Export capability, max power, SOC limits,
and safety gates still apply.

`system.pv_charge_balance_deadband_percent` defines the SOC gap where the bias
starts. `system.pv_charge_balance_full_bias_percent` defines the gap where the
configured bias reaches full strength.

`system.pv_charge_balance_strength` controls the maximum PV-first charge
balancing bias. Values above `1.0` are clamped to `1.0`.

`system.battery_kwh_weighting` weights battery top-up by configured battery
capacity.

`system.soc_reconcile_interval` controls how often SOC/mode reconciliation is
checked, measured in EMS cycles. Use `0` to disable cyclic reconciliation.

Manual no-write validation flags:

```json
{
  "system": {
    "dry_run": true,
    "allow_hardware_writes": true,
    "allow_state_reconciliation_writes": true
  }
}
```

## Automatic Update

```json
"auto_update": {
  "enabled": false,
  "channel": "stable",
  "stable_releases": "fix",
  "frequency": "weekly",
  "day": "tue",
  "window_start": "00:00",
  "window_end": "05:00",
  "include_influxdb": false
}
```

The Admin console reads this section; the EMS does not. In the console it is
**Automatic update** among the **System features** on the **Features** tab,
and the **Updates** page shows whether it is on, when it runs next and how the
last run ended. It is off by default.

Switched on, the Admin console looks once a minute whether a run is due. A run
is due on the days `frequency` names (`weekly` on `day`, `daily`, `weekdays`
Monday to Friday, `weekend` Saturday and Sunday), from a minute in the window
`window_start` to `window_end` until the window closes. The minute is drawn at
random once for the installation and kept in
`data/admin/state/auto-update.json`, so installations spread over the window
and the Updates page can name the run exactly. The same time in both keys runs
at that time, with half an hour to start in; a window that ends before it
starts runs past midnight and belongs to the day it starts. The times are kept
in the zone `system.timezone` names, else the host's, else the Admin
console's own.

A run installs what the Updates page itself offers as a forward move, through
the same Guided Upgrade, with its defaults: a backup first, the config check,
the diagnostics.

- `channel` `stable` with `stable_releases` `fix` takes the newest fix
  release of the line that runs (v0.11.3 to v0.11.5), even when a newer line
  is out; a new line such as v0.12.0 can carry one-way changes and is left for
  you. `all` takes the newest stable release the page proposes, a new line
  too.
- `channel` `latest` takes the rolling build once the release catalogue names a
  newer build number than the one that runs; while either build number is
  unknown it installs nothing.

A run that needs your decision (an MQTT migration to review, an unfinished
Guided Setup, a move the console will not make by itself) or meets another
update or InfluxDB job is skipped and named under **Updates**; the next run
tries again. A run that fails, is cancelled or does not finish within three
hours **pauses** the automatic update: it starts nothing until you press
**Resume** on the Updates page. With `include_influxdb` a finished run is
followed by the bundled InfluxDB upgrade the Updates page offers, which makes
its own backup first. The Appliance Manager never updates itself here.

## Cleanup

`cleanup` sets what the Admin console removes so the disk does not fill with
old update images, and is on by default. It is read at each run, so a change
needs no restart.

| Key | Default | Meaning |
| --- | --- | --- |
| `enabled` | `true` | `false` removes nothing and checks no free space. |
| `keep_builds` | `5` | EMS and Admin builds that stay after an update, the running one and the way back among them; `0` keeps all. |
| `keep_influxdb_images` | `2` | InfluxDB images that stay, the running one and an InfluxDB upgrade's way back among them; `0` keeps all. |
| `min_free_space_gb` | `1` | Free space, in GB, an update needs on the disk the installation lives on; `0` checks nothing. |
| `backups.full` | `5` | Full backups (system sets) that stay, also those made by hand; `0` keeps all. |
| `backups.config` | `10` | Automatic config backups that stay; `0` keeps all. |
| `backups.databases` | `5` | Automatic database backups that stay; `0` keeps all. |
| `backups.influxdb` | `3` | Automatic InfluxDB backups that stay; `0` keeps all. |

After each update, once the new build is recorded as known good, the oldest
EMS and Admin images beyond `keep_builds` are removed, and of the `influxdb`
repository the oldest images tagged with an InfluxDB 2.x version beyond
`keep_influxdb_images`. Never removed: an image a container uses, the build
that runs and the one before it, an image a pending update needs, the
InfluxDB image `docker-compose.yml` runs, the two an InfluxDB upgrade record
names, the InfluxDB image this Admin ships, any image of another repository.
An unused `influxdb:2.x` image of another program on the same computer is an
InfluxDB image like the bundled one's; set `keep_influxdb_images` to `0`
there. See [System Build pairing](system-build-pairing.md) for the rules.

Before an update downloads anything, when you choose a version on the
Updates page or the automatic update does, the Admin console runs the same
cleanup and then measures the free space of the disk the installation lives
on. The build before the running one stays here too: the Admin keeps its
digests in `previous-known-good.json` beside the known-good record, and until
the known-good build first changed under this Admin, the cleanup before an
update removes no image. Docker keeps its images in its own data directory;
where that is another disk than the installation's, the check does not
measure it. The backup cleanup below runs first as well. With less than
`min_free_space_gb` free the version is not checked
(`not_enough_space`), and the update says how much is free and how much it
needs. The update's preflight, before its backup, checks again. A disk the
Admin cannot measure lets the update go on.

The backup cleanup runs after every backup the Admin console makes and before
each update. Per kind it keeps the newest `backups.<kind>` and removes older
ones. Counted are, of the config, database and InfluxDB backups, only the
automatic ones: an archive named `auto` (the EMS brought the settings file up
to date) or `rollback` (made before a restore), and one the Admin recorded in
`backup-origins.json` in its data directory as made before an update or an
InfluxDB upgrade. The running EMS makes an update's backup with its own
`emsctl`, which names it `manual`; one made before that record existed counts
as made by hand. Full backups (system sets) are counted all, as only the
Backups page makes them. The backup an InfluxDB upgrade record names stays,
with any set that holds it; when that record cannot be read nothing is
removed.

## Battery Full-Charge Assist

`battery_full_charge_assist.enabled` defaults to `true` for new configs. The
switch and every setting below are operating values:
they live in `runtime-state.json` (the first live start moves them out of
`config.json`), the Admin console changes them under **Features**,
`emsctl.py full-charge-assist enable|disable` switches the assist, and the EMS
takes a change in its next cycle, without a restart. When enabled, EMS tracks battery-backed
devices in the core state database and can temporarily request `socSet=1000` so
firmware reaches its Max-SoC state within `interval_days`.

On first enable with an empty EMS state database, EMS assumes the battery was
recently full and schedules the first assist for `now + interval_days`. It does
not immediately start AC charging only because the feature was enabled. If the
feature is disabled and later enabled again, EMS treats that as a new tracking
start and seeds the schedule from the current time, unless an assist or restore
is already active.

`battery_full_charge_assist.assist_window_days` allows an early start when the
device is due soon and current SOC is at or above
`battery_full_charge_assist.assist_start_soc`. On the due day the assist starts
at midnight regardless of current SOC, unless firmware already reports
`socLimit == 1`. Until `battery_full_charge_assist.force_time` (Admin:
**AC charge time**, local `HH:MM`) on the day it started, it takes the battery's
charge from the device's own PV: the device feeds out only the PV above its
reported charge ceiling. From then on it may charge from AC (see
[The day's PV first](../battery-full-charge-assist.md#the-days-pv-first)).
Local is the zone the EMS runs in; in Docker that is `TZ` (see
[Time zone](../docker.md#time-zone)).

`battery_full_charge_assist.enable_ac_charge_mode` controls whether a running
assist requests AC input mode from `force_time` on, through the existing runtime
AC mode intent foundation; without it the assist charges from PV alone until
the battery is full. There is no separate assist-owned `acMode` writer.

`storage.state_database_path` (before the storage section
`battery_full_charge_assist.state_database_path`, [storage.md](storage.md))
defaults to `data/ems_state.sqlite`. This is a core EMS database and is independent of the
dashboard database. Deleting it resets full-charge assist history and the
remembered enabled/disabled state.

More detail: [battery-full-charge-assist.md](../battery-full-charge-assist.md).

## Dashboard

`dashboard.enabled` starts the optional web dashboard alongside the EMS loop.
It is read-only by default. Runtime write mode is unavailable until a local
admin password is configured with `emsctl dashboard set-password`.

`dashboard.host` and `dashboard.port` define the listen address. The template
uses `0.0.0.0:8080`.

`storage.history_database_path` (before the storage section
`dashboard.database_path`, [storage.md](storage.md)) stores local SQLite
history, the largest writer on an SD card. Relative paths are resolved from
the project directory.

`dashboard.history_hours` controls automatic cleanup. Keep it short-term; the
dashboard API supports `1h`, `6h`, `12h`, and `24h` ranges.

`dashboard.write_interval_seconds` limits how often the EMS loop persists
dashboard telemetry. The default is `5`.

`dashboard.auth_file` stores dashboard password hash metadata. Missing file
means dashboard auth is not configured and write mode is unavailable.

`dashboard.ssl_enabled` switches the same dashboard port from HTTP to HTTPS.
When enabled, `dashboard.ssl_cert_file` and `dashboard.ssl_key_file` are used.
If either file is missing and `dashboard.ssl_auto_generate=true`, EMS creates a
self-signed LAN certificate and restricts the private-key file permissions.

`dashboard.session_idle_timeout_seconds` (default `1800`) is the login idle
timeout that slides on genuine user activity. `dashboard.session_absolute_max_seconds`
(default `43200`) is the hard cap on a session's lifetime measured from login.
For both, `0` disables the bound (an explicit "infinite" opt-in) and negative
values are rejected back to the default. The secure defaults are 30 min / 12 h;
disabling a bound weakens the "walk away → logged out" and stolen-cookie
protections. They also tighten the one sign-in of the Admin Console, which
reads them when it starts and takes a value only where it is shorter than its
own 30 min / 12 h (never `0`), and they time the EMS's own sign-in on port
8080 while the console is down.

`dashboard.signpost`, which v0.10.7 to v0.10.10 offered to make the
dashboard's own port only point to the Admin console, ended with v0.11.0; a
config that still holds it is not read for it. The console reaches the EMS
through `data/run/dashboard.sock`.

`dashboard.animation_mode` (default `normal`) controls how much the animated
energy-flow view animates. It is purely visual and never affects control, auth
or data. Treat it as a preference and accessibility setting rather than a
performance one: measured in Firefox on a GPU, `off` leaves the frame rate
unchanged and makes the dashboard's main-thread work 1.3 to 2.3 times more
expensive, because the remaining cost is a layout flush that a running animation
keeps small. Whether it still pays on a device weak enough for the saved
compositor work to dominate has not been measured.

- `normal` — full animated flow view (pipe motion, glow/blur filters).
- `reduced` — keeps state colours and basic flow indication but drops glow
  filters and slows pipe motion.
- `off` — no continuous pipe animations and no glow/blur filters.

The browser-level `prefers-reduced-motion` setting is always respected on top of
this mode. The value is exposed read-only at `/api/ui-config` and applied as a
root CSS class by the frontend.

`dashboard.remember_open_sections` (default `false`) lets each browser keep the
sections of the Devices page's cards it opened or closed (**More values**,
**Diagnosis**, **Full-charge assist**, …), per device, in its own storage
(`ems-modern.openSections`), and find them so on its next visit. Off, every
visit starts with them folded, and a browser forgets what it kept at its next
visit. It is purely visual, read at each start and exposed read-only at
`/api/ui-config`.

`dashboard.flow_links` puts a web page of your own behind the energy flow on the
Overview: `solar`, `battery`, `grid` and `home`, each a web address, for
example an OpenDTU behind solar and a Shelly behind grid. None is set by
default, and a link cleared in the Admin console is removed from the file. Only an `http://` or `https://` address with a host, and no user name or
password before the host, becomes a link; any other value is read as none, so
no other kind of address ever reaches the page. A blank or a control character
inside the address makes it none too: write a space in a path as `%20`.
A link opens in a new tab. The **Per device** view keeps the links of home and
grid; its solar and battery belong to each device, so they open the device's
own pages (below) and never these. A node without a link of its own takes
the page of the one device behind it: solar the inverter's page of the one
device with solar, battery the battery's page of the one device with a
battery, and grid the grid meter's page. The
values are exposed read-only at `/api/ui-config`, which answers without a
sign-in like the live values, so a link must not carry a password or a token.
Like the other installation values they take effect after the EMS restarts.

```json
"dashboard": {
  "flow_links": {
    "solar": "http://192.168.1.50/",
    "battery": "",
    "grid": "http://192.168.1.40/",
    "home": ""
  }
}
```

Each device and the grid meter can name a web page of their own as well, which
the **Devices** page opens from their cards: `link` in a `devices[]` entry of
any kind, an external MQTT device and a consumer included, and
`grid_meter.link`; the **Consumers** page opens a consumer's from its row. A device's `link_scope` says what its page
belongs to: `both` (the default, also for a value the EMS does not know), the
`inverter` only or the `battery` only. A card opens the inverter's page from
its head and the battery's from its battery part; a page for both is opened
from the head alone. `battery_link` gives the battery a page of its own, for
example its battery management's, instead. The addresses are read as the flow
links are, exposed at `/api/ui-config` under `device_links` without a sign-in,
so like those a page's address must not carry a password or a token, and they
take effect after the EMS restarts. The Admin console offers them under
**Advanced** on every device card and on the grid meter's; a card of an
inverter without a battery, or of a consumer, offers the page alone.

```json
"devices": [
  {"name": "WR1", "ip": "192.168.1.100", "sn": "…", "link": "http://192.168.1.100/", "link_scope": "inverter", "battery_link": "http://192.168.1.101/"},
  {"name": "Balcony", "type": "opendtu_http", "ip": "192.168.1.70", "serial": "…", "link": "http://192.168.1.70/"}
],
"grid_meter": {"type": "shelly", "ip": "192.168.1.40", "link": "http://192.168.1.40/"}
```

Dashboard and Admin runtime writes are constrained by the configured system and
device power limits. For example, a runtime `max_total_power` update cannot
exceed the configured `system.max_total_power`, and a device runtime `max_power`
update cannot exceed that device's configured `max_power`; the EMS holds an
operating value above its limit at the limit (`operating_power_above_limit`).
The Admin's **Save and apply** writes the operating settings it changed through
this same whitelist, and lowers an operating power above a limit it lowered; a
value the runtime validator rejects is refused before anything is saved.
Pure-config keys (ports, credentials,
`grid_meter.*`, `min_soc`, …) are not runtime-writable and still take effect only
after an EMS restart.

The dashboard also sends browser security headers, caps JSON request bodies,
and limits concurrent Server-Sent Events connections. These protections are for
local hardening; public exposure should use a VPN, reverse proxy, strong TLS,
and external access control.

## Diagnostics and Logging

```json
"diagnostics": {
  "log_level": "info",
  "log_buffer_lines": 5000,
  "log_redaction": false,
  "frost_recorder": true
}
```

The Admin console shows the three log values under **Diagnostics & logging**
on its **Expert** tab, and the frost recorder as a feature of its own,
**Frost recorder** among the **System features** on its **Features** tab.

`diagnostics.log_level` controls log verbosity. Common values are `info` and
`debug`. The default `info` level focuses on lifecycle events (startup,
dashboard/Influx start), actual hardware/state writes, and warnings/errors
(unreachable devices, write failures, invalid config, stale telemetry). Normal
per-cycle control-loop traces (`output_control_state`,
`output_control_deadband_hold`, `output_control_ramp_limited`, unchanged
reconciliation events, repeated `winter_mode_state`) are emitted at `debug`;
set `log_level` to `debug` to see them.

`diagnostics.log_buffer_lines` (default `5000`) sizes the in-memory log ring buffer
that backs the dashboard's Logs page. It is count-based, so quieter systems retain a longer
window; ~5000 lines covers well over 15 minutes at typical settings and costs a
few MB of RAM. `diagnostics.log_redaction` (default `false`) masks secret-looking
values in served log lines; enable it for shared/remote deployments.

These three are read at each start. Releases before this one kept them as
`system.log_level`, `dashboard.log_buffer_lines` and `dashboard.log_redaction`:
such a config is read as if it named them here, and a value `diagnostics`
already holds stays. A live start whose `config_upgrade.on_startup` is not
`disabled` moves them into `diagnostics` behind the upgrade backup, as does
the config upgrade; otherwise the file keeps them where they are. A value
missing or unreadable here takes its default; a log level that names no level
reads as `info`.

`diagnostics.frost_recorder` (on by default) records, while a battery is
cold, what the device reports and every write the EMS sends it, for the
support bundle. It is an operating value: the first live start moves it to
the runtime state, and the dashboard's **Diagnose** page, the Admin console
and `emsctl frost-recorder` switch it without a restart. Where it writes is
`storage.frost_trace_location`: `ram` (the default, which a reboot loses),
`disk` (`data/diagnostics/`) or `path`, the directory `storage.frost_trace_dir`
names, read at each start. An unreadable value takes its default; `path`
without that directory reads as `disk`. Builds of main before this one kept
the place as `diagnostics.frost_recorder_location`: in `config.json` it moves
to `storage.frost_trace_location`, and one an installation set in its runtime
state is used until `storage` names a place (see
[The frost trace](storage.md#the-frost-trace)).

## Energy Savings

`energy_savings.enabled` controls lightweight daily SQLite energy statistics.
The statistics use measured inverter AC output from the device telemetry, not
control targets or requested output limits.

`energy_savings.price_per_kwh` and `energy_savings.currency` are stored on each
daily row when that row is created. Historical savings are summed from the
stored daily values, so old days are not recalculated if the configured price
changes later. A price of `0.0` still tracks kWh and reports zero savings.

`energy_savings.max_sample_delta_seconds` protects the integration from large
false jumps after restarts or downtime. Intervals above this value are skipped.

`energy_savings.timezone` defines the calendar timezone used for daily
statistics and period lookups such as Today and Yesterday. It defaults to
`Europe/Berlin`.

## Forecast

`forecast` switches on the PV, consumption and battery forecast and says where
the installation stands ([user guide](../user/dashboard/forecast.md),
[internals](forecast.md)). It needs InfluxDB: it is switched on only while
`influxdb.enabled` is, and InfluxDB is switched off only once it is. Every key
but `forecast.apikey` is an operating value: the first start moves it into the
[runtime state](runtime-state.md#forecast-fields), and a change takes effect
within seconds, without a restart. The forecast never changes the control.

| Key | Default | Meaning |
| --- | --- | --- |
| `forecast.enabled` | `false` | Learn, fetch the weather and forecast |
| `forecast.latitude`, `forecast.longitude` | `null` | The place in decimal degrees, north and east positive; sent rounded to 0.02°. Without both the forecast stays idle (`forecast_location_missing`) |
| `forecast.place_name` | `null` | The place's name as the Admin's place search picked it (up to 128 characters), shown beside the coordinates; never sent, never served by the dashboard or written to its log, redacted by diagnose. A write that moves a coordinate without naming the place clears it |
| `forecast.history_days` | `365` | How far back it learns from (30–3650) |
| `forecast.level_full_probability` | `0.6` | Chance of a full battery from which a day counts as good (level 2) |
| `forecast.level_unlikely_probability` | `0.2` | Chance below which a day counts as poor (level 0); must stay below the one above: a save that crosses them is refused, and a pair crossed by hand falls back to both defaults, which `diagnose` names |
| `forecast.level_surplus_kwh` | `2.0` | Surplus after a full battery from which a good day counts as excellent (level 3) |
| `forecast.surplus_window_w` | `500` | PV beyond the consumption from which a time counts into the surplus window |
| `forecast.publish.enabled` | `false` | Publish the values over MQTT under `ems-forecast/` |
| `forecast.publish.broker` | `null` | The broker profile of `zendure_mqtt.brokers` to publish to, the built-in broker's included; a Zendure cloud broker is refused. The Admin offers the profiles it can publish to (`ems.config.forecast_publish_targets`: switched on, and either read by an enabled MQTT device or the MQTT grid meter, whose account the EMS keeps, or holding the built-in broker's own account, or no `credentials_ref`; the built-in broker only while it is switched on, also without a profile, which choosing it adds) and refuses a save that leaves publishing on without one; Guided Setup leaves the three publish settings out |
| `forecast.publish.interval_seconds` | `300` | How often every value is sent again (30–3600) |
| `forecast.apikey` | `""` | Only for commercial use: an Open-Meteo key, which switches the forecast's requests to its customer service; set it here, the Admin console does not show it |
| `forecast.nominatim_enabled` | `true` | The Admin's place search looks a postal code up at a Nominatim server; `false` sends a postal code to Open-Meteo like a name; the Admin reads it at each search |
| `forecast.nominatim_url` | `"https://nominatim.openstreetmap.org/search"` | The Nominatim server it asks; another http(s) address switches it, an empty or unreadable value means OpenStreetMap's; the Admin reads it at each search |

Numbers outside their range are taken at the nearest bound; a coordinate that
is not a number on the globe reads as missing. Two InfluxDB retention keys
belong to it: `influxdb.retention.thirty_minute_days` and
`influxdb.retention.forecast_days`, ten years each
([InfluxDB](influxdb.md#the-forecasts-buckets)).

## Output Control

`system.output_control` is advanced tuning for fast control loops. Most users
should keep the defaults. The ramp and target-deadband knobs below are surfaced
as primary Admin fields (they no longer require opening Advanced settings); the
remaining smoothing and bypass fields stay expert-level. All defaults listed
here apply to newly created configurations only — an existing `config.json`
keeps whatever it already sets, except an old default the EMS moves once (see
[Old Defaults](#old-defaults)). They are operating values: the first live start
moves them into `runtime-state.json`, the Admin console changes them there, and
the EMS takes a change in its next cycle
([Control Tuning Fields](runtime-state.md#control-tuning-fields)).

`load_deadband_w` ignores very small load changes before target calculation
(default 5 W).

`target_deadband_w` holds the total system target when the newly desired total
is only slightly different (Admin label: **System deadband**). New
configurations default to 5 W.

`filter_enabled` smooths the grid reading before the EMS acts on it (Admin
label: **Filter load signal**). It is off by default: the EMS acts on each
reading once, as it comes. Measured on a SolarFlow 800 Pro 2, a written target shows at
the grid after about 2 s and battery output reaches it before the next 5 s
cycle, and a smoothing filter then counted a load step twice: a median over two
readings is their mean, the older one being the error the last write already
corrected. In the control-loop simulation with those dynamics and the ramps out
of the way (`tests/test_grid_filter_default.py`), a 1000 W rise overshot by
about 180 W and took about 40 s to stay within 25 W with a window of 2 and an
EMA of 0.85, and settled in the next cycle with the filter off. Switch it on
for a meter whose readings jump: its defaults, a window of 2 and an EMA of
0.85, are the light filter; the settings below apply only while the filter is
on. v0.10.8 to v0.10.10 shipped it on with a window of 1 and an EMA of 1.0,
which pass every reading unchanged and regulate exactly as the filter off.

`filter_method` selects the filter. The default is `median_ema`.

`median_window` is the number of load samples used for median filtering. The
default, 2, is a light filter; 1 passes each reading on.

`ema_alpha` controls exponential smoothing. Higher values react faster; the
default, 0.85, is a light filter; 1 follows the median alone.

`sign_change_fast_response_enabled` lets the median/EMA filter react faster
when `raw_load` has already crossed zero with meaningful magnitude but the
smoothed value still points in the old direction.

`sign_change_threshold_w` is the fixed watt threshold used to qualify a
sign-change mismatch. It is intentionally a fixed configurable value in V1, not
a percentage of system power.

`sign_change_filter_reset_factor` controls how strongly the smoothed value is
pulled toward `raw_load` during a sign-change mismatch. `1.0` resets directly to
`raw_load`. Lower values keep a softer transition.

`ramp_enabled` limits total target changes per cycle. A ramp of `0` sets no
limit in its direction.

`ramp_up_w_per_cycle` limits how fast the total target can rise (Admin label:
**System ramp up**). New configurations default to 500 W per cycle, 750 W while
the house imports `large_import_bypass_w` or more. With the filter off, as it
ships, it limits how far one wrong reading, or a load of a few seconds, moves the output
in a cycle.

`ramp_down_w_per_cycle` limits how fast a charge grows (Admin label: **System
ramp down**). New configurations default to 300 W per cycle. A falling output
follows the reading at once, down to zero: there the limit only cost export,
17 s of it after a 1000 W load switched off instead of 8 s in the control-loop
bench (found-issues 40). Below zero a falling total is a growing charge, and a
SolarFlow 800 Pro 2 raises its AC charge by only some 100 W per second after a
2 s dead time (70–170 W/s measured): without the limit, a surplus that grew, or
one reading of a surplus, is answered with a charge several hundred watts beyond
what the device reaches before the next reading, and the total overshoots. The
limit counts from zero, so leaving an output for a charge takes at most this
much charge in the first cycle.

`device_ramp_enabled` limits per-device target changes. It is off by default:
the total ramp already limits what the devices do together, and a per-device
ramp below it held a single device back while the total counted on it, so the
total overshot. In the control-loop simulation (`tests/test_ramp_defaults.py`),
one device with it on went 900, 600, 400 and 200 W over a 1000 W drop and then
to nothing, and 600, 800 and 700 W over a 500 W rise.

`device_ramp_up_w_per_cycle` limits per-device upward changes while the
per-device ramp is on (Admin label: **Device ramp up**), 400 W per cycle by
default.

`device_ramp_down_w_per_cycle` limits per-device downward changes while the
per-device ramp is on (Admin label: **Device ramp down**), 200 W per cycle by
default.

`large_import_bypass_w` can bypass normal smoothing during large imports.

`large_export_bypass_w` can bypass normal smoothing during large exports.

`bypass_ramp_multiplier` increases ramp speed during bypass situations.

`telemetry_max_age_seconds` marks device telemetry as stale after this age. It
is also what the energy statistics treat as measured: a reading inside this
window is integrated, so a single failed read leaves no hole (see
[../dashboard.md](../dashboard.md)).

`stale_telemetry_ramp_factor` reduces ramp speed when telemetry is stale: the
total ramp limits are multiplied by it. Telemetry is stale while any one
device's last answer is older than `telemetry_max_age_seconds`, so a single
unreachable device keeps it stale for as long as it does not answer. `0` holds
the total target where it is until telemetry is fresh again (with
`telemetry_max_age_seconds` at `0`, which makes every reading stale, it never
moves). The factor never holds or slows a move that reduces a running AC
charge: up to idle that move takes the configured ramp, so the way back from a
grid charge is not held by stale telemetry. A ramp limit of `0` means no limit,
and the factor does not make one.

`write_dead_time_seconds` (default `0`, off; at most `10`) is for a device that
follows a new target more slowly than the next grid reading comes: a new
reading that reaches the EMS within this time after the power moved is not
regulated on. Every held reading delays the regulator by a cycle, and a dead
time shorter than the device takes makes a charge behind a pushed meter switch
back and forth, so set it to the time the device takes to follow a write,
neither shorter nor longer. A reading is corrected for the targets sent after
it arrived whatever this says. See
[Dead time after a write](control-logic.md#dead-time-after-a-write).

`direction_change_dead_time_seconds` (default `10`, also the most; `0` off)
is for a device sent into or out of an AC charge, which changes its mode
before any power moves. A new reading is held until the device reports the
power of its new direction and a reading arrived after that report, at most
this long after the switch went out, however many readings that is. Since
telemetry is fetched after the meter is read, a switch holds one reading of a
meter that has one every cycle even for a quick device, and no more for it,
so the time bounds the hold for a slow device or a charge that never shows.
See
[Dead time after a direction change](control-logic.md#dead-time-after-a-direction-change).

## AC Charging

On by default, like the other features. It draws from the grid only against
your own export, so an installation that never exports never charges — but a
config upgrade does enable it for an installation that predates the feature, and
`docs/user/safety.md` says what to set beforehand if that is not wanted. The
switch and the thresholds are operating values that the first live start moves
into `runtime-state.json` and the EMS takes in its next cycle
([AC Charging Fields](runtime-state.md#ac-charging-fields)); the three limits
stay here.

```json
"ac_charge_control": {
  "enabled": true,
  "charge_start_w": 150,
  "charge_hysteresis_w": 115,
  "entry_confirm_cycles": 5,
  "entry_window_cycles": 7,
  "max_charge_entries_per_hour": 12,
  "exit_confirm_cycles": 2,
  "exit_import_w": 1000,
  "min_device_charge_w": 50,
  "hold_charge_w": 25,
  "max_total_charge_power_w": 0,
  "surplus_export_devices": 1,
  "surplus_export_min_headroom_percent": 5,
  "surplus_export_limit_w": 0,
  "surplus_export_limit_seconds": 120,
  "surplus_export_hold_minutes": 15
}
```

| Key | Meaning |
|---|---|
| `enabled` | Whether the EMS may charge from surplus at all. An operating value, kept in the runtime state. |
| `charge_start_w` | Surplus needed before charging starts |
| `charge_hysteresis_w` | How far below the start threshold charging continues; the shipped 115 ends a charge at 35 W of surplus left |
| `entry_confirm_cycles` | Observations that must show surplus before charging starts; one per new meter reading |
| `entry_window_cycles` | How many recent observations those are counted within |
| `exit_confirm_cycles` | Readings since a charge began that must show no surplus left before it ends, counted within `entry_window_cycles`; until then the devices stay in charge mode with at least 25 W each. `1` ends a charge on the first. Default `2` |
| `exit_import_w` | A grid import of at least this ends a charge at once, without the count; `0` waits for the count in every case. Default `1000` |
| `min_device_charge_w` | The smallest charge worth putting a device into charge mode for; a smaller share goes to another device. Default `50` (1 to 1000) |
| `hold_charge_w` | The smallest charge a device already charging keeps, while the exit is confirmed and while its share falls below `min_device_charge_w`; never above that. Default `25` (1 to 500) |
| `max_charge_entries_per_hour` | Safety limit on how often a device may enter charging; it also bounds how often the full-charge assist takes its AC input back after failed cycles returned it |
| `max_total_charge_power_w` | Highest combined charging power across all devices; `0` (the default) sets none beyond the devices' own |
| `surplus_export_devices` | How many devices that cannot store their PV (battery full, or none) may pass all of it out at once (`gridReverse = 1`, the app's export switch) while another device can charge it; every other device the EMS manages gets `gridReverse = 2`. It switches only models with PV inputs. `0` stops the EMS setting the switch: an export it allowed is refused once more, otherwise the device keeps the value last written. Default `1` |
| `surplus_export_min_headroom_percent` | Room (`socSet` minus SoC) the charging device needs before the first device that cannot store its PV starts passing it; once passing, any room keeps it. Default `5` |
| `surplus_export_limit_w` | Refuses the export again when the meter shows more feed-in than this for `surplus_export_limit_seconds` while a device passes its PV; `0` (the default) sets no limit |
| `surplus_export_limit_seconds` | How long the feed-in must stay above `surplus_export_limit_w`. Default `120` |
| `surplus_export_hold_minutes` | How long the export stays refused after that, or after no charge followed an allowed export within the grace (at least 120 s). Default `15` |

The lower edge of the charge band is **derived**, not configured:

```text
stop = max(0, charge_start_w - charge_hysteresis_w)
```

Deriving it this way makes an *inverted* pair impossible; it cannot prevent a
*collapsed* one. A `charge_hysteresis_w` of 0, or a `charge_start_w` of 0, puts
entry and exit at the same threshold, and charging then starts and stops
repeatedly until the hourly entry cap holds it back — measured at 24 direction
changes in 200 loops against a steady surplus, against one for the shipped band.
The values are never rewritten, but `ac_charge_band_collapsed` says so once at
startup and once at each change of the thresholds.

so a configuration whose stop threshold sits above its start threshold cannot be
expressed. The confirmation window is likewise never shorter than the count it
must hold.

Entry counts five of the last seven observations by default, rather than five in
a row or an average. Each observation is judged against the threshold on its
own, so a single deep spike cannot stand in for a sustained surplus; counting
within a window means one brief dip does not discard the confirmation. Leaving
charge is always immediate and is never gated by any of these values.

See [control-logic.md](control-logic.md) for the direction rules and
[../user/safety.md](../user/safety.md) before enabling it.

### Per-device keys

| Key | Default | Meaning |
|---|---|---|
| `ac_discharge_enabled` | `true` | Whether the EMS may command this device to supply the house. `false` forbids output only: a positive target becomes `0` and is written, so a running discharge ends; the device takes no output share and is never parked at the standby floor; it may still be charged. An operating value, kept in the runtime state; a runtime value that is not a boolean forbids output (`ac_discharge_runtime_value_invalid`). |
| `ac_charge_enabled` | `true` | Whether this device may be charged from surplus. Whether the *model* can is decided separately by the hardware catalogue. An operating value, kept in the runtime state. |
| `max_charge_power_w` | `0` | Highest charging power for this device. `0` uses the ceiling the device reports for itself, or its model's rated charge power when it reports none. |

### Why the charge limit is not the output limit

The two describe different paths with different ratings, and the difference is
physical, not bookkeeping.

Feeding out, an inverter's current **adds** to the house current on a circuit
whose breaker sits upstream of the injection point — the breaker never sees the
inverter's contribution, which is why a balcony plant is limited at the source.
Charging, the current is drawn through that breaker and protected by it.

So the EMS never borrows one as the other. A SolarFlow 800 Pro 2 reports an
800 W output limit and a 1000 W charge ceiling, and both numbers are correct.

| Precedence | Source |
|---|---|
| 1 | `devices[].max_charge_power_w`, when set — capped by the device's reported ceiling, or by its model's rated charge power when it reports none, because the device has to accept the command |
| 2 | The ceiling the device reports (`chargeMaxLimit`, or `chargeLimit`) |
| 3 | The rated charge power of the device's resolved model, when it reports no ceiling at all |
| — | A device that reports a ceiling of `0` has refused a charge; neither the rating nor `max_charge_power_w` overrides that |
| — | A device with none of these charges nothing and logs `ac_charge_ceiling_unknown`; setting the key explicitly unblocks it |
| — | Whatever the source, never above the rated charge power of a model that has one: a reported ceiling above what the catalogue says the model takes is not believed |

On MQTT the result is additionally held to the device's `max_power`, because the
MQTT client refuses any command above it before publishing, charge included.

`ac_charge_control.max_total_charge_power_w` is a different question again: it is
the **installation's** limit — your circuit and your fuse — not the devices'.
Nothing in the EMS can measure that, so it stays a number you set; `0`, the
default, sets none, as the fuse protects a circuit against what is drawn
through it.

Charging additionally requires the device's resolved hardware model to carry an
AC charge path in the hardware catalogue. That is a property of the model, not
of the installation — see
[../user/supported-setups.md](../user/supported-setups.md). Each model records
what its permission rests on (`charge_evidence`): `measured` for the one model
put on a probe here, `vendor_catalogue` for the rest.

## Winter Settings

Winter mode is optional but enabled by default. `winter.enabled` is an
operating value: switch it on the dashboard, in the Admin settings or with
`emsctl.py winter enable|disable`; a value in `config.json` seeds the runtime
state only where it holds none yet (see [Config vs
Runtime-State](#config-vs-runtime-state)). The months, both reserves, the step
and the step hour below are operating values too, changed in the Admin
settings and taken at once. The EMS runs the runtime state's, so a value
edited into `config.json` by hand does not take effect once the runtime state
holds one.

`winter.months` defines active winter months as numbers from `1` to `12`.

`winter.summer_min_soc` is the target `minSoc` outside winter mode.

`winter.winter_min_soc` is the desired winter `minSoc`.

`winter.ramp_step_percent` is the daily winter step, at most 3.

`winter.adjust_hour` is the local hour from which the `noon_step` policy takes
its daily step, in the zone the EMS runs in; in Docker that is `TZ` (see
[Time zone](../docker.md#time-zone)).

`winter.policies` names the default winter policy for `pv_battery` and
`battery_only` devices; a PV-only device has no plan. `devices[].winter_policy`
overrides it for one device; `auto` keeps the type default. A battery device
whose model the hardware catalogue lists without PV inputs, or with
`pv_kwp: 0`, is battery-only. See
[winter-mode.md](../winter-mode.md#device-types-and-policies).

Winter mode writes no `inputLimit`. The former `winter.ac_charge_power` key no
longer exists; one left in an existing `config.json` is ignored, whatever its
value (see [winter-mode.md](../winter-mode.md#no-ac-charge-limit)).

Winter logic runs as SOC reconciliation. It does not change normal output target
calculation and must not create per-cycle mode writes.

More detail: [winter-mode.md](../winter-mode.md).

## Device Settings

Each Zendure device entry defines static installation data. An E3/DC, an
inverter an OpenDTU reads or a PV inverter read over SunSpec, shown on the
dashboard, is a `devices[]` entry too, but a read-only one with only a few
fields; see [E3/DC as a read-only device](#e3dc-as-a-read-only-device),
[Inverter read by an OpenDTU](#inverter-read-by-an-opendtu-opendtu_http) and
[PV inverter read over SunSpec](#pv-inverter-read-over-sunspec-sunspec_modbus).

```json
{
  "name": "INV_1",
  "ip": "198.51.100.100",
  "sn": "YOUR_SN",
  "smart_mode": 1,
  "max_power": 800,
  "pv_kwp": 1.0,
  "pv_priority_factor": 1.0,
  "battery_kwh": 1.0,
  "unused_pv_inputs": [],
  "ac_discharge_enabled": true,
  "ac_charge_enabled": true,
  "max_charge_power_w": 0,
  "min_soc": 15,
  "max_soc": 100
}
```

`name` is the local device name used in logs, the dashboard and CLI
commands.

`ip` is the local Zendure device IP address.

`sn` is the Zendure device serial number.

`smart_mode=1` is runtime/RAM mode.

`max_power` is the default maximum output target for this device.

`pv_kwp` is the configured PV size used for PV-first weighting.

`pv_priority_factor` is the default PV-first priority for this device. It can
be overridden at runtime without editing `config.json` or restarting the EMS:

```bash
python3 emsctl.py device WR1 pv-priority-factor 1.3
```

`battery_kwh` is the configured battery capacity used for battery weighting.
Whether a device has a battery at all is not configured: it is the pack count
the device reports. An inverter without packs, such as a SolarFlow 800 without
battery, is left out of the dashboard's average SOC and of battery weighting on
its own, and `battery_kwh: 0` does not mark a device as batteryless.

`unused_pv_inputs` names the PV inputs with no module, by number from 1 to 4,
for example `[1]`. A device reports every input it has, an empty one as 0 W,
and nothing in its report tells an empty input from a dark one. The device
tile leaves a named input out of its **Solar** fold and the InfluxDB history
does not record it (`solarN`); the PV total, the control and everything else the
device reports stay as they are. It is optional and the same for every device
that reports its inputs one by one: a Zendure device, an
[external device](#external-devices-over-mqtt-external_mqtt) and an
[inverter an OpenDTU reads](#inverter-read-by-an-opendtu-opendtu_http), a
[PV inverter read over SunSpec](#pv-inverter-read-over-sunspec-sunspec_modbus)
that lists its MPPT inputs and an
[E3/DC](#e3dc-as-a-read-only-device), whose built-in inverter reports two strings.
A number outside 1 to 4 is not read, and `diagnose` warns
about it (`device_unused_pv_inputs_invalid`). The EMS reads it when it starts.

While it runs, the EMS also watches each input's highest power of the day. An
input that stays at or below 1 W through three days in a row on which another
input of the same device reached 50 W, or an input named here that reaches
50 W today or did the day before, becomes a hint on the device's card in the
Admin console, with a button that marks it empty or in use. A day on which no
input reaches 50 W counts neither way, and a day the input gives any light
starts the count again. The hint changes nothing by itself; see
[The PV input watch](runtime-state.md#the-pv-input-watch).

`min_soc` and `max_soc` are static SOC boundaries in percent. Use `0` to leave
the corresponding value unmanaged. Where winter mode plans nothing for the
device, `min_soc` is written to it, but a raise only once it leads the SoC by at
most three points and does not land on it (see
[winter-mode.md](../winter-mode.md#why-three-points)); a lowering is written at
once, and nothing is written while the device's report carries no `minSoc`.
Both are read once, when the EMS starts, as whole percent: a value that is no
number from 0 to 100 (`"abc"`, `150`, `-5`, `true`) is left unmanaged like `0`,
and `event=device_soc_limit_invalid` names the device and key. The EMS still
starts, as it does for an invalid `max_power`; the device keeps its own bound.

`enabled` is optional and defaults to `true`. It means the same thing for every
transport: `"enabled": false` removes the device from the control loop, for a
local-API device exactly as for a Zendure MQTT control device. A non-boolean
value (for example the string `"false"`) is never trusted as enabled and also
removes the device, so a mistyped flag cannot silently keep an inverter under
EMS control; the EMS writes it as `false` at start
([Switches Written As Text](#switches-written-as-text)). A disabled device gets no runtime defaults and diagnose does not
list it as controllable, and a disabled Zendure MQTT device that only reports
telemetry is not read, shown on the dashboard or counted either. A config whose only devices
are disabled has no control device and does not start.

Static device metadata stays in `config.json`, not in runtime-state.
`pv_priority_factor`, `ac_charge_enabled`, `ac_discharge_enabled` and
`offgrid_socket_mode` are operating values and live in the runtime state.

A device this project cannot control -- no local API, its values published on
MQTT by something else -- is not a `devices[]` entry of the kind described above
but one of type `external_mqtt`, for the devices the hardware catalog lists; see
[External Devices over MQTT](#external-devices-over-mqtt-external_mqtt).

## Grid Meter Settings

`grid_meter.type` selects the local household/grid power meter implementation.
Positive values mean grid import and negative values mean grid export, unless
the physical device is installed or reports values differently. Run
`emsctl config init` for guided setup.

Only `grid_meter` is active. `grid_meter_alternatives` may list further meters,
each a complete `grid_meter` block, kept switched off with their settings: the
EMS never reads them, and the Admin console's Devices tab switches one on in
place of the active meter, which goes off in its place. Like every installation
setting, a switch takes effect when the EMS restarts. An entry of the list that
is no meter block is ignored by both and stays as written.

### Supported grid meters

| Device / integration | `grid_meter.type` | Required fields | Notes |
| --- | --- | --- | --- |
| Shelly Pro/Plus Gen2/Gen3 | `shelly` | `ip` | Uses `/rpc/Shelly.GetStatus` |
| Shelly 3EM Gen1 | `shelly_3em_gen1` | `ip` | Uses `/status` |
| everHome EcoTracker | `ecotracker` | `ip` | Uses `/v1/json` |
| HomeWizard P1 Meter | `homewizard_p1` | `ip`, `serial` and `token` from pairing (opt. `port`) | Local API v2 over HTTPS, `/api/measurement`; pair once by pressing the meter's button. See below. |
| powerfox poweropti | `powerfox_poweropti` | `ip`, `token` (the API key) | Local API `/value`, OBIS `1.7.0`; needs powerfox PRO. See below. |
| DSMR P1 meter through a TCP bridge | `dsmr_p1_tcp` | `ip`, `port` | Raw P1 telegrams over TCP, read-only. See below. |
| Zendure Grid Meter via local HTTP | `zendure_grid_meter_http` | `ip` (opt. `port`) | Internal/discovery generic type. Local REST `/properties/report`, reads `total_power`. Works for both D0 and Smart Meter 3CT. Manual setup offers the concrete 3CT/D0 local-API types below. |
| Zendure Smart Meter 3CT — Local API | `zendure_smartmeter_3ct_http` | `ip` (opt. `port`) | Local REST `/properties/report`, reads `total_power`. Shares the Zendure local-HTTP reader with the D0 local-API meter. |
| Zendure Smart Meter D0 — Local API | `zendure_smartmeter_d0_http` | `ip` (opt. `port`) | Local REST `/properties/report`, reads `total_power`. Same shared reader as the 3CT; a distinct type so a D0 is never stored as a 3CT. |
| Tasmota HTTP / SmartMeter | `tasmota_http` | `ip` or `url`, `power_path` (opt. `export_path`) | Uses `Status 10` JSON; also the decrypting readers for Austrian and Swiss meters |
| Zendure Smart Meter D0 — Local MQTT | `zendure_smartmeter_d0` | `mqtt.topic` + (`mqtt.broker_ref` or `mqtt.host`) | Optional alternative; D0 preset, numeric payload |
| Generic MQTT grid meter | `mqtt` | `mqtt.host`, `mqtt.topic`, `mqtt.payload_format` | Numeric or JSON payload; JSON may name a separate export value (`mqtt.export_value_path`), as for a Linky through a ZLinky_TIC; `mqtt.value_scale` turns kW into W, as for a Swiss CH-SMR reader. |
| SunSpec meter via Modbus TCP | `sunspec_modbus` | `ip`, `unit_id` (opt. `port`) | Read-only; the first SunSpec meter model (201 to 204, 211 to 214) at that unit, read once per control cycle. See below. |
| Huawei, Sungrow, Carlo Gavazzi EM24, Victron GX, smart-me, IAMMETER, Circutor Wibeee | `huawei_sun2000_modbus`, `sungrow_sh_modbus`, `carlo_gavazzi_em24_modbus`, `victron_gx_modbus`, `smart_me_modbus`, `iammeter_wem3080t_modbus`, `wibeee_modbus` | `ip` (opt. `port`, `unit_id`) | Read-only; the device's own published register map. See below. |
| E3/DC storage system via Modbus TCP | `e3dc_modbus` | `ip` (opt. `port`, `unit_id`) | Read-only; grid power at the E3/DC root power meter, read once per control cycle. See below. |
| Tibber Pulse IR — local bridge (experimental) | `tibber_pulse_bridge` | `ip`, `credentials_ref` (opt. `port`, `node_id`) | The meter's SML telegram from the bridge's local web server; the password stays in the secret store. See below. |

### Shelly Pro/Plus Gen2/Gen3 (`shelly`)

The EMS reads `http://<ip>/rpc/Shelly.GetStatus`. By default it uses the
aggregate `em:0.total_act_power` value and falls back to summing all `em1:*`
clamp values if the aggregate is unavailable.

The optional `grid_meter.channels` field selects individual clamps. Valid
values are `a`, `b`, `c`, `em1:0`, `em1:1`, and `em1:2`. Do not use `total` or
`sum` in `channels`.

Example: Shelly Pro/Plus with all clamps:

```json
{
  "grid_meter": {
    "type": "shelly",
    "ip": "192.0.2.50"
  }
}
```

Example: Shelly selected clamp C:

```json
{
  "grid_meter": {
    "type": "shelly",
    "ip": "192.0.2.50",
    "channels": ["c"]
  }
}
```

Multiple selections such as `["a", "c"]` sum only the selected clamps.

### Shelly 3EM Gen1 (`shelly_3em_gen1`)

The EMS reads `http://<ip>/status`. By default it prefers the top-level
`total_power` value and otherwise sums all numeric `emeters[].power` values.

The optional `grid_meter.channels` field selects phases or clamps. Valid values
are `a`, `b`, `c`, `0`, `1`, `2`, `emeter:0`, `emeter:1`, and `emeter:2`.
Phase letters are case-insensitive. When `channels` is configured, the EMS
ignores `total_power` and sums only the selected `emeters[].power` values:

```text
a / 0 / emeter:0 -> emeters[0].power
b / 1 / emeter:1 -> emeters[1].power
c / 2 / emeter:2 -> emeters[2].power
```

The EMS does not invert the sign automatically. Correct reversed clamp polarity
on the device.

Example: Shelly 3EM Gen1 with all phases:

```json
{
  "grid_meter": {
    "type": "shelly_3em_gen1",
    "ip": "192.0.2.51"
  }
}
```

Example: Shelly 3EM Gen1 selected phases A and C:

```json
{
  "grid_meter": {
    "type": "shelly_3em_gen1",
    "ip": "192.0.2.51",
    "channels": ["a", "c"]
  }
}
```

### everHome EcoTracker (`ecotracker`)

The EMS reads `http://<ip>/v1/json` and uses the flat JSON `power` field.
Phase values and energy counters are not required for EMS control.

Example: everHome EcoTracker:

```json
{
  "grid_meter": {
    "type": "ecotracker",
    "ip": "192.0.2.60"
  }
}
```

### HomeWizard P1 Meter (`homewizard_p1`)

The EMS reads `https://<ip>/api/measurement`, HomeWizard's documented local API
v2, and uses `power_w`: the sum of all phases, positive while importing and
negative while exporting. API v1 is not used; HomeWizard is phasing it out.
The P1 Meter also reads the P1 or customer interface of meters in Austria,
Switzerland, Sweden and Luxembourg; where the grid operator encrypts it, the
operator's key goes into the HomeWizard app, never into the EMS.

**Pairing.** API v2 answers only with a token the meter hands out after its
button was pressed. Pair the meter once: in the Admin Console, choose the meter
type, enter the address and click **Pair with the meter**, then press the button
on the P1 Meter within a minute; or answer the HomeWizard questions of
`python3 emsctl.py config init`, which waits for the button the same way.
Pairing stores three keys: `serial`, the meter's serial number; `token`, a
secret the Admin Console never shows; and `pairing_name`, the name this
installation paired under (`local/ems_solarflow#` and six hex digits, made up at
the first pairing). The meter revokes a name's token when that name pairs again,
so every installation keeps its own name: several installations, a second one
in dry-run for example, can pair and read the same meter, and pairing again only
ever replaces the installation's own pairing. That replacement takes effect
at once, before anything is saved: until the new pairing is saved, this
installation cannot read the meter. Both the console and `config init` say so
before they pair again. A meter that keeps no further pairing answers
`reason=no_room`. An installation set up from another one's backup carries
that installation's name and token: both read the meter, but pairing again on
either revokes the other's token, so delete `pairing_name` there, from
`grid_meter` and from every meter in `grid_meter_alternatives`, before pairing
it on its own. The Admin Console and `emsctl diagnose` refuse a
name that is not of the documented form (`local/` and up to 40 letters, digits,
spaces or `-_\/#`); reading the meter does not need the name, so the EMS keeps
reading, and the next pairing makes up a new one; the Admin Console first takes
the first valid name a meter kept switched off holds.

**Identity.** The meter answers HTTPS only, with a certificate HomeWizard's
Appliance Access CA issued for `appliance/p1dongle/<serial>`. The EMS trusts that
CA alone, which it ships, and reads only the meter whose certificate names the
paired serial: if the address now belongs to another meter, every read fails
with `reason=other_meter` instead of reading the wrong meter. A refused token
fails with `reason=unauthorized`; pair the meter again.

**Freshness.** When the meter reports the time the smart meter sent a
measurement (HomeWizard marks every data point optional), a time stamp that has
not moved for 30 s means the smart meter has stopped sending: the read counts as
failed, so the EMS holds instead of regulating on a frozen value. Without a time
stamp this check cannot run. A DSMR 5 meter sends a new reading every second, an older DSMR 4 meter
only every 10 seconds, and the P1 Meter answers with the last one in between.
The time stamp also tells each new reading, and the EMS regulates once per
reading ([One correction per reading](control-logic.md#one-correction-per-reading)),
so the default loop interval of 5 s needs no change. Only a P1 Meter that sends
no time stamp hands one DSMR 4 reading to two control cycles at 5 s, and its
correction counts twice: for such a meter set the loop interval to 11 s or
more, in the Admin Console or with `python3 emsctl.py system loop-interval 11`
(the value in `runtime-state.json` overrides a hand edit of `config.json`), and
`system.output_control.telemetry_max_age_seconds` to at least twice that, for
example 22, so a single missed read does not already count as stale.
`emsctl diagnose --hardware` reads the meter once, names the DSMR version and,
for a DSMR 4 meter, warns when a reading counts twice or when the telemetry
window is too short for the loop interval the EMS uses
(`homewizard_p1_slow_meter`).

Example: HomeWizard P1 Meter, as pairing leaves it (`port` defaults to 443):

```json
{
  "grid_meter": {
    "type": "homewizard_p1",
    "ip": "192.0.2.61",
    "serial": "0a1b2c3d4e5f",
    "token": "<set by pairing>",
    "pairing_name": "local/ems_solarflow#3f9a1c"
  }
}
```

### powerfox poweropti (`powerfox_poweropti`)

The EMS reads `http://<ip>/value` with the API key in the `X-API-KEY` header,
once per control cycle, and uses the OBIS value `1.7.0` in watts. The local API
needs the powerfox PRO service and poweropti firmware 2.02.07 or later; without
them the poweropti answers 401, which the EMS logs as `powerfox_read_error`.
The API key is the device ID printed on the poweropti's label. It lives in
`grid_meter.token`, a secret like an MQTT password: the Admin Console shows only
that one is stored, and saving without typing it again keeps it.

How the poweropti reports export has not been confirmed on hardware. The EMS
reads a negative `1.7.0` as export, and when the poweropti also sends the export
power `2.7.0`, it subtracts that from a non-negative `1.7.0`. Check the sign
once while the PV exports, in the dashboard or with
`python3 emsctl.py diagnose --hardware`, before you switch off `dry_run`.

The answer carries the poweropti's own time stamp. When it has not moved for
30 s, the optical head has lost the meter, and the reading counts as failed
instead of being regulated on.

Example: powerfox poweropti (`port` defaults to 80):

```json
{
  "grid_meter": {
    "type": "powerfox_poweropti",
    "ip": "192.0.2.62",
    "token": "<device ID from the label>"
  }
}
```

### DSMR P1 meter through a TCP bridge (`dsmr_p1_tcp`)

A Dutch or Belgian smart meter sends a telegram on its P1 port every second
(DSMR 5) or every ten seconds (older meters). A bridge such as a
P1-to-WiFi gateway, or ser2net on a small computer with a P1 cable, passes the
raw telegrams on over TCP; the EMS connects to it and never sends anything.
Use this type only for a bridge that hands out the telegrams unchanged and
unencrypted, which rules out the encrypted P1 port of Luxembourg's meters; a
HomeWizard P1 Meter has its own type. A Belgian Fluvius meter sends DSMR 5
telegrams once its P1 port is opened in the Fluvius customer portal.

The EMS keeps one connection and takes, once per control cycle, the newest
whole telegram that arrived since the last cycle, without waiting for one.
Grid power is `1-0:1.7.0` (drawn) minus `1-0:2.7.0` (fed in), both in kW. A
telegram that carries a checksum must match it. Between two telegrams the last
one stands; when none has arrived for 15 s the reading counts as failed and the
EMS opens the connection again, because a bridge that restarted never says so
on a connection that only receives. P1 bridges use no common port, so
`grid_meter.port` is required: set what the bridge is configured for.
`python3 emsctl.py diagnose --hardware` opens a second connection and waits up
to 11 s for one telegram; a bridge that serves one client at a time, as ser2net
does by default, refuses it while the EMS is connected.

Example: DSMR P1 meter through a TCP bridge:

```json
{
  "grid_meter": {
    "type": "dsmr_p1_tcp",
    "ip": "192.0.2.63",
    "port": 23
  }
}
```

### Zendure Grid Meter via local HTTP (`zendure_grid_meter_http`)

The **recommended** Zendure grid-meter connection. The EMS reads
`http://<ip>:<port>/properties/report` (port defaults to 80 and the discovered
port is preserved) and uses the flat JSON `total_power` field. This is a local
REST endpoint that needs no MQTT broker and no app MQTT configuration; current
known firmware exposes it without authentication.

Both a Zendure D0 and a Smart Meter 3CT serve the same flat report, so numeric
`total_power` alone makes the meter usable and its sign is used as reported. The
per-phase fields (`a_aprt_power`, `b_aprt_power`, `c_aprt_power`) are **not** used
to identify the model — a D0 reports the same fields — and `meterType` /
`protocolType` are **not** treated as proven D0 identifiers.

The older `zendure_smartmeter_3ct_http` type is accepted as a backward-compatible
alias for the same client, so existing configs keep working.

Example: Zendure grid meter via local HTTP:

```json
{
  "grid_meter": {
    "type": "zendure_grid_meter_http",
    "ip": "198.51.100.50"
  }
}
```

### Zendure Smart Meter 3CT / D0 — Local API (`zendure_smartmeter_3ct_http`, `zendure_smartmeter_d0_http`)

When you know the model, use the concrete local-API type instead of the generic
one. Both read the same flat `total_power` from `/properties/report` through the
**shared** Zendure local-HTTP reader (there is no second HTTP client); only the
config type and the user-facing label differ, so a manually added D0 is never
stored or shown as a 3CT. Each needs only `grid_meter.ip` (the discovered port
is preserved). The D0 stays read-only regardless of transport, and the sign is
used as reported (positive import, negative export).

```json
{
  "grid_meter": {
    "type": "zendure_smartmeter_d0_http",
    "ip": "192.168.1.60"
  }
}
```

The Local API (`zendure_smartmeter_d0_http`) and Local MQTT
(`zendure_smartmeter_d0`) D0 entries are strictly separate: the HTTP entry
carries only `ip`/`port`, the MQTT entry carries only the `grid_meter.mqtt`
block. Switching a meter between them drops the fields that do not belong to the
selected transport.

### Tasmota HTTP / SmartMeter (`tasmota_http`)

With `grid_meter.ip`, the default endpoint is
`http://<ip>/cm?cmnd=Status%2010`. Alternatively, set `grid_meter.url` to an
explicit endpoint. `grid_meter.power_path` is always required and must contain
the dot-separated path to the current power value, or a JSON Pointer starting
with `/` for a key that contains dots. The keys depend on the active Tasmota
meter script, so the EMS does not guess them. A script that reports import and
export apart names the export with `grid_meter.export_path`; the EMS subtracts
it, so export reads negative. Both values must be in W: Tasmota's meter script
scales a value in kW by its divisor.

**Austria and Switzerland.** Smart meters there have a customer interface.
Austrian grid operators encrypt it and hand the customer the key on request
(for example in the Wiener Netze Smart Meter portal or by form from Netz NÖ);
Swiss ones may run it encrypted or not. A Tasmota reader with the SML driver decrypts it when the key is in its
meter script (`=so4,<key>`); Tasmota's documentation ships scripts for the
Iskra AM550 and Siemens IM350/IM351 (Wiener Netze, Wels Strom) and the
Landis+Gyr E450 (Switzerland), and the gPlugM for the E450/E570 runs Tasmota.
The key stays in the reader; the EMS reads its Status 10 JSON as from any
Tasmota reader. Nothing here is confirmed on hardware.

Example: Tasmota SML using the default endpoint:

```json
{
  "grid_meter": {
    "type": "tasmota_http",
    "ip": "192.0.2.70",
    "power_path": "StatusSNS.SML.Power_curr"
  }
}
```

Example: Tasmota with an explicit URL and OBIS-style key:

```json
{
  "grid_meter": {
    "type": "tasmota_http",
    "url": "http://192.0.2.70/cm?cmnd=Status%2010",
    "power_path": "StatusSNS.SM.16_7_0"
  }
}
```

Example: an Austrian Tasmota reader that reports import (`1_7_0`) and export
(`2_7_0`) apart, in W:

```json
{
  "grid_meter": {
    "type": "tasmota_http",
    "ip": "192.0.2.71",
    "power_path": "StatusSNS.SM.1_7_0",
    "export_path": "StatusSNS.SM.2_7_0"
  }
}
```

### Zendure SmartMeter D0 (MQTT) (`zendure_smartmeter_d0`)

An **optional alternative** to local HTTP, for a D0 already publishing to a
broker. The EMS subscribes to an existing MQTT broker; it does not run a broker,
never publishes, and never writes to the D0. The default topic is
`Zendure/sensor/<serial>/totalPower`, and the payload is numeric watts:

```text
positive = grid import
negative = grid export
```

Configure the topic (and `payload_format`, `max_age_seconds`) under
`grid_meter.mqtt`. For the connection, prefer a named broker profile with
`broker_ref` so host, port, TLS and credentials live once in
`zendure_mqtt.brokers` and the broker password is never duplicated into the
`grid_meter` block:

```json
{
  "grid_meter": {
    "type": "zendure_smartmeter_d0",
    "mqtt": {
      "broker_ref": "local_mqtt",
      "topic": "Zendure/sensor/D0DEMO123456/totalPower",
      "payload_format": "number",
      "max_age_seconds": 15
    }
  },
  "zendure_mqtt": {
    "brokers": {
      "local_mqtt": {
        "enabled": true,
        "source": "local_mqtt",
        "host": "192.0.2.10",
        "port": 1883,
        "tls": false,
        "username": "YOUR_MQTT_USER",
        "password": "YOUR_MQTT_PASSWORD"
      }
    }
  }
}
```

Rules:

- The D0 topic must be exactly `Zendure/sensor/<serial>/totalPower` — four
  segments, a non-empty serial, and no MQTT wildcards (`+`/`#`). Extra path
  segments, the `number` write channel, a foreign/cloud prefix, or a
  leading/trailing separator are rejected. The canonical topic is generated from
  the serial, so entering the serial in guided setup is enough.
- The referenced broker profile must **exist**, be **enabled**, use
  `source: local_mqtt`, and carry a valid **host** and **port**. Admin preview
  validates the broker through the same EMS Core resolver used at startup, so a
  preview that is `ready` will not be rejected at runtime. Zendure Cloud MQTT D0
  grid meters are not supported (cloud topic prefixes carry the secret account
  app key).
- The MQTT port must be an integer in the range **1–65535**. An explicit invalid
  port (`0`, `-1`, `70000`, `"broken"`, a boolean, …) is **rejected**, never
  silently replaced or clamped. When the port is omitted, the protocol default
  applies (`1883` plain, `8883` for TLS).
- TLS is supported via the broker profile (`"tls": true`; use
  `"tls_insecure": true` only when you explicitly accept unverified
  certificates — it skips certificate-chain *and* hostname verification, which
  is required for brokers with self-signed certificates such as the Zendure
  cloud broker). The grid-meter MQTT client applies TLS before connecting and
  never publishes.
- Several local brokers stay separate: each discovered broker keeps its own
  profile and `broker_ref`, so credentials and TLS settings never cross broker
  boundaries.
- The legacy inline form (host/port/username/password directly under
  `grid_meter.mqtt`, no `broker_ref`) still works. Do **not** combine `broker_ref`
  with inline connection fields — that is rejected as ambiguous.

Live D0 validation currently depends on external tester feedback.

Example: legacy inline broker configuration:

```json
{
  "grid_meter": {
    "type": "zendure_smartmeter_d0",
    "mqtt": {
      "host": "192.0.2.10",
      "port": 1883,
      "username": "YOUR_MQTT_USER",
      "password": "YOUR_MQTT_PASSWORD",
      "topic": "Zendure/sensor/D0DEMO123456/totalPower",
      "payload_format": "number",
      "max_age_seconds": 15
    }
  }
}
```

### Generic MQTT grid meter (`mqtt`)

Use this type for custom MQTT-based meters. It uses the same MQTT client and
backend as the D0 preset. Set `grid_meter.mqtt.payload_format` to `number` for
a plain numeric payload, or to `json` and provide
`grid_meter.mqtt.value_path` for a JSON payload.

MQTT meters cache the latest parsed value. The control loop does not wait for a
message. If no value has arrived, or its age exceeds
`grid_meter.mqtt.max_age_seconds`, the meter is treated as stale: the
last cached value is still reported, and the controller holds its target until
a fresh value arrives.

Example: Generic MQTT JSON payload:

```json
{
  "grid_meter": {
    "type": "mqtt",
    "mqtt": {
      "host": "192.0.2.10",
      "port": 1883,
      "topic": "meter/grid",
      "payload_format": "json",
      "value_path": "power.total",
      "max_age_seconds": 15
    }
  }
}
```

For a numeric payload, use `"payload_format": "number"` and omit `value_path`.

A path can also be a JSON Pointer starting with `/`, for a key that contains
dots, such as `/meter/1.7.0`; in a pointer a number indexes into a list. `grid_meter.mqtt.value_scale` multiplies the
values into W: 1 (the default) for W, 1000 for kW, -1 for a meter that counts
export as positive.

A JSON payload that carries export as a positive value of its own takes
`grid_meter.mqtt.export_value_path` as well: the EMS subtracts that value from
the `value_path` one. Until a message has carried the export value once, a
message without it fails the reading, so a mistyped path shows up at once;
after that, a message without it counts as no export.

#### A Swiss smart meter reader in the CH-SMR format

Swiss smart meter readers that follow the VSE recommendation *CH-SMR* (chapter
6, approved June 2025) publish the meter's values as one JSON message on
`dt/<group>/<id_ims>/ds`, with power drawn (`1.7.0`) and fed in (`2.7.0`) in
kW. The keys contain dots, so the paths are JSON Pointers; the scale turns kW
into W. A reader can report no faster than the meter's interface, which the
recommendation asks for at least every 10 s and every 5 s where possible, the
slow end for regulation. Which readers already send CH-SMR is not confirmed.

```json
{
  "grid_meter": {
    "type": "mqtt",
    "mqtt": {
      "host": "192.0.2.10",
      "topic": "dt/home/12345678/ds",
      "payload_format": "json",
      "value_path": "/meter/1.7.0",
      "export_value_path": "/meter/2.7.0",
      "value_scale": 1000,
      "max_age_seconds": 30
    }
  }
}
```

#### An ESPHome P1 or DLMS reader

An ESPHome node with the `dsmr` component (a P1 reader such as a SlimmeLezer)
reports power drawn and power fed in as two sensors in kW. For the encrypted
customer interface of Austrian and Swiss meters, ESPHome's `dlms_meter`
component decrypts with the grid operator's key on the node and reports the
OBIS codes `1.0.1.7.0.255` and `1.0.2.7.0.255` in W; build the same template
sensor from those (without the `* 1000`). Add a template sensor on the node that publishes the grid
power in W, and read its MQTT state topic as a plain number:

```yaml
sensor:
  - platform: dsmr
    power_delivered:
      id: power_delivered
    power_returned:
      id: power_returned
  - platform: template
    name: "Grid power"
    unit_of_measurement: W
    update_interval: 1s
    lambda: return (id(power_delivered).state - id(power_returned).state) * 1000;
```

The node needs an `mqtt:` block with your broker: many P1 readers ship with
ESPHome's native API only, which publishes nothing to MQTT. ESPHome then
publishes the sensor on `<topic prefix>/sensor/grid_power/state`; use that
topic with `"payload_format": "number"`.

#### Linky (France) through a ZLinky_TIC and Zigbee2MQTT

A LiXee ZLinky_TIC on the Linky's TIC port, paired with Zigbee2MQTT, publishes
the meter's values as one JSON message on `zigbee2mqtt/<friendly name>`. The
Linky reports apparent power only, in VA: `apparent_power` is the power drawn
(`SINSTS` in standard mode, `PAPP` in historic mode) and `injected_v_a` the
power fed in (`SINSTI`, only in standard mode with production on, which
Zigbee2MQTT's `production` option controls). Leave `export_value_path` out on a
Linky that does not report `injected_v_a`; with it set, the meter reads nothing
until the first `injected_v_a` arrives. The active-power fields
`active_power` (`CCASN`) are points of the meter's load curve, not live values,
and must not be used.

Apparent power is at least the active power, so the EMS sees a little more
import than flows while the power factor is below one, and may leave a small
export where a meter in watts would regulate to zero. Zigbee2MQTT publishes
only when the ZLinky reports; watch how often messages arrive (for example with
`mosquitto_sub -v -t zigbee2mqtt/linky`) and set `max_age_seconds` above that
interval, or the EMS holds as if the meter were stale. Nothing here is
confirmed on hardware.

Example: Linky through a ZLinky_TIC and Zigbee2MQTT:

```json
{
  "grid_meter": {
    "type": "mqtt",
    "mqtt": {
      "host": "192.0.2.10",
      "port": 1883,
      "topic": "zigbee2mqtt/linky",
      "payload_format": "json",
      "value_path": "apparent_power",
      "export_value_path": "injected_v_a",
      "max_age_seconds": 30
    }
  }
}
```

### SunSpec meter via Modbus TCP (`sunspec_modbus`)

Many inverters and meters serve their measurements as SunSpec models over
Modbus TCP. The EMS finds the `SunS` marker at register 40000, 0 or 50000,
follows the model chain at `grid_meter.unit_id` to the first meter model
(201 to 204, which carry the total real power `W` with a scale factor, or 211
to 214, which carry it as a float), and then reads `W` once per control cycle,
over one connection that it opens again after a failure. It only ever reads.

SunSpec meters report `W` positive when power is drawn from the grid, which is
what the EMS expects of a meter at the grid connection point. A meter
installed elsewhere, or the wrong way round, reads with another meaning or
sign; check the value once while the PV exports, in the dashboard or with
`python3 emsctl.py diagnose --hardware`, before you switch off `dry_run`.

The unit ID depends on the device:

- **Fronius:** the inverter serves its primary Smart Meter at unit ID 200 once
  Modbus TCP is switched on in its web interface (*SunSpec Model Type* int + SF
  or float, both are read).
- **Kostal Smart Energy Meter:** serves its own measurements; its Modbus TCP
  settings name the unit ID to use.
- **Kostal Plenticore G2 (software 02.12 or later), G3 (3.04.01 or later)
  and MP G3 (3.05.00 or later):** serves the meter connected to it as model 203 on **port 1502** at
  unit ID 71. Set *Settings › Modbus/Sunspec (TCP)* to *big-endian (ABCD)
  Sunspec*; the default little-endian setting is not SunSpec.
- **SolarEdge:** an inverter with a SolarEdge meter serves the meter model
  after its own models, usually at unit ID 1. Whether its meter counts export
  as negative depends on how the meter is set up, so check the sign as above.

Example: Fronius Smart Meter through the Fronius inverter (`port` defaults to
502):

```json
{
  "grid_meter": {
    "type": "sunspec_modbus",
    "ip": "192.0.2.64",
    "unit_id": 200
  }
}
```

### Modbus TCP meters with a published register map

Seven devices publish where they keep the grid power in a Modbus document of
their own. The EMS reads each by a fixed profile, once per control cycle and in
one request, over one connection that it opens again after a failure. It only
ever reads. Each needs `grid_meter.ip`; `port` and `unit_id` default to the
device's own values.

| `grid_meter.type` | Device | Defaults | What is read |
| --- | --- | --- | --- |
| `huawei_sun2000_modbus` | Huawei SUN2000 inverter with a DTSU666 power meter | port 502, unit 1 | Register 37113 (I32, W), which Huawei counts positive when feeding into the grid, so the EMS turns the sign; register 37100 must report the meter online. |
| `sungrow_sh_modbus` | Sungrow SH hybrid inverter with the smart meter wired to it | port 502, unit 1 | Input register 5601 (S32, W, low word first), positive when buying from the grid. |
| `carlo_gavazzi_em24_modbus` | Carlo Gavazzi EM24 with Ethernet (EM24-E1) | port 502, unit 1 | Register 0x0028 (INT32, W×10, low word first), imported power positive. |
| `victron_gx_modbus` | Victron GX device (Cerbo GX, Venus OS) | port 502, unit 100 | Registers 820 to 822 (int16, W), the grid power of each phase, added up. |
| `smart_me_modbus` | smart-me Telstar or Telstar CT | port 502, unit 1 | Register 0x2004 *Active Power Total* at Modbus address 0x2003 (int32 big-endian, mW). |
| `iammeter_wem3080t_modbus` | IAMMETER WEM3080T three-phase meter | port 502, unit 1 | Address 32 (int32, high word first, W), the total active power. |
| `wibeee_modbus` | Circutor Wibeee | port 502, unit 1 | Register 6 (S32, W, low word first), the total active power. |

What each device needs first:

- **Huawei:** an installer enables Modbus TCP in FusionSolar. Through the
  SDongle the port is 502; on the inverter's own access point it is 6607. The
  SDongle is known to serve one Modbus client at a time.
- **Sungrow:** the value is valid only when the meter is wired to the
  inverter. Sungrow asks for at least one second between requests; the EMS asks
  no sooner than 0.75 s, allowing for the control loop's jitter.
- **Victron:** switch Modbus TCP on in the GX settings. Only useful where the GX
  already reads the grid meter.
- **Wibeee:** set *Data Refresh Time* to `-1` in the device's web settings;
  Wibeee's document does not say which direction its sign counts, so check it.
- **smart-me:** smart-me asks for at most one request every 2 seconds; the EMS
  asks about that often, no sooner than 1.75 s to allow for the control loop's
  jitter, and a control cycle in between gets the last reading. Its
  sheet does not say which direction counts positive, so check it.
- **IAMMETER:** it measures with current clamps; the sign follows how they
  face, so check it. Only the three-phase WEM3080T has a documented total.

None of these is confirmed on hardware. Check the sign once while the PV
exports, in the dashboard or with `python3 emsctl.py diagnose --hardware`,
before you switch off `dry_run`. The network scan does not find these devices;
add them by hand.

Example: Victron GX (`port` 502 and `unit_id` 100 are the defaults):

```json
{
  "grid_meter": {
    "type": "victron_gx_modbus",
    "ip": "192.0.2.65"
  }
}
```

### Tibber Pulse IR — local bridge (`tibber_pulse_bridge`, experimental)

The Tibber Pulse IR is a battery-powered reading head on the meter's infrared
port and a bridge in a wall socket that it radios to. The EMS reads the bridge's
local web server, never the Tibber cloud. If you can, use another grid meter;
the [Tibber Pulse IR guide](../user/tibber-pulse.md) says why. **This meter is
experimental and comes without guaranteed support:**

- the bridge's web server was built for setting it up, not for continuous
  polling, and often takes about 1.5 s to answer;
- new values arrive only every 2–3 s;
- the bridge now and then serves a damaged telegram;
- Tibber updates the bridge over the air and has changed the unofficial local
  interface before (September 2026: `/data.json` became `/node_data.json`).

Background, measurements and sources:
[docs/user/tibber-pulse.md](../user/tibber-pulse.md).

**Reading.** A background worker reads the bridge with HTTP Basic login
`admin` and the bridge password. It asks for the raw SML telegram
(`/node_data.json?node_id=N`, falling back to `/data.json` on firmware before
1794) until it holds a first reading; each answer names the meter the
configured reading head sees. Then it takes the telegrams the bridge streams
on `/ws` as they come, about every 3 seconds.
Firmware 1794 and later stream nothing to a WebSocket handshake, so the worker
sends a plain `GET /ws` with the login and cuts the SML frames out of the raw
stream (issue #341). The stream carries every reading head of the bridge, so
only the configured head's meter counts, named by the meter's server ID or its
96.1.0 entry; a meter that names itself in neither way is only asked for. A
damaged frame or another head's is skipped, and does not count towards
releasing the pinned CRC variant below; neither does a repeated telegram
count as a new reading. The stream is given 15 seconds per new reading. The
bridge itself pauses now and then, up to half a minute in a tester's capture
(issue #341), with the connection open; the reading counts as failed once it
is older than the maximum age below, as with every grid meter, whatever the
stream does, and opening a stream anew costs the bridge less than the poll
every 3 seconds it replaces. A stream that ends after a new reading is opened
again, no sooner than a poll would come. One that brings none in 15 seconds
hands over to asking for a
telegram at most every 3 seconds, never both at once: for five minutes, twice
as long after each further hand-over in a row, up to an hour;
`tibber_pulse_stream_fallback` names the reason and `tibber_pulse_stream_retry`
the next try. A refused login hands over for five minutes without doubling,
and the polls then tell whether the password is wrong. After a stream that
carried only other meters' telegrams one poll names the meter afresh: a head
moved to another meter is streamed again at once, an unchanged one hands over.
A stream answer that switches protocols, redirects or comes in chunks counts as
one that brings nothing. `emsctl diagnose` and the Admin's search read the
bridge too, so run them while the EMS is reading it only when needed. The
control loop never waits on the bridge: each cycle takes the last good reading
the worker holds. Like the MQTT grid meter, that reading
serves every cycle while it is young enough, so when the bridge is slower than
the loop a cycle can get the reading the previous cycle already used. At
start, before `--preflight` and before `emsctl grid-meter test`, the EMS waits
up to 15 seconds for the first good reading; without one it logs
`grid_meter_not_ready` at start, and the preflight fails. A login that cannot
work is retried every 30 seconds, and a bridge that does not answer, or
answers with a server error, waits twice as long before each next try, up to
the same 30 seconds.

A reading older than `system.output_control.telemetry_max_age_seconds`
(default 10 seconds) counts as a failed meter read, the same age the device
telemetry is held to, and the meter's health counts its age from when
the telegram arrived. A reading is new only when the meter's frame changed;
a bridge whose reading head stopped keeps serving its last telegram, which
therefore ages out instead of looking fresh. The first telegram after the
start is only the baseline: the first reading is the next telegram that
differs from it, so a head that stopped before the start never looks fresh. While reads fail, the log warns
`tibber_pulse_read_error` when the reason changes and then once a minute.

**Decoding** ([`ems/sml.py`](../../ems/sml.py)):

- the frame CRC is checked, and a damaged telegram is dropped, never used.
  Meters send X.25 or Kermit in either byte order; once three different
  intact telegrams agree on one variant, only that one is accepted, and ten
  telegrams in a row that miss it release it again
  (`tibber_pulse_crc_released`), for a head moved to another meter;
- the scaler is applied and the unit must be watts;
- the grid power is the signed total 16.7.0, or else import 1.7.0 minus export
  2.7.0, which also stands in for a signed total with an unusable unit or
  scaler;
- a reading without a sign is refused, because it cannot tell import from
  export;
- the sign bug of DZG DVS74 meters is corrected only where libsml corrects it:
  serials 42000000–48999999 and 55000000–58999999, a payload of one or two
  bytes. Every other meter keeps the sign it sends;
- a scaler outside −128…127 (SML's Integer8) makes that value unreadable; an
  odd entry the EMS does not need does not cost the telegram;
- a value beyond ±50 kW is rejected as implausible.

**The password.** It is printed on the bridge. It is never written to
`config.json`: the Admin Console saves it, encrypted, in `config/secrets/` (a
`bridge-<ref>.json` record), and `credentials_ref` names it.

- Without `credentials_ref` the install stays in no-write mode, as with any
  missing setup field.
- A reference whose password is missing or cannot be decrypted does not stop
  the EMS: the meter starts, sends no request, reports every read as failed
  (`no_password`), and `diagnose` says why.
- The worker reads the password from the store again while it has none and
  after the bridge refused one, so a password saved or corrected in the Admin
  Console takes effect within half a minute, without restarting the EMS.
- A block the EMS cannot use at all (no `ip`, a non-canonical reference, a
  port or node out of range) ends the start with `startup_abort`
  `reason=grid_meter_invalid`.

| Field | Default | Meaning |
| --- | --- | --- |
| `ip` | required | Address of the bridge in the local network: an IPv4 address or host name, without scheme, port or path. |
| `credentials_ref` | required | Name of the saved bridge password (Admin Console › Settings › Devices › *What the search may use*). |
| `port` | `80` | Port of the bridge's web server. |
| `node_id` | `1` | Which reading head on the bridge, `1`–`255`; the bridge's Pulse page lists them. |

The bridge's web server is off in normal operation and has to be switched on
once, permanently: see [docs/user/tibber-pulse.md](../user/tibber-pulse.md).

Example:

```json
{
  "grid_meter": {
    "type": "tibber_pulse_bridge",
    "ip": "192.0.2.70",
    "credentials_ref": "tibber-bridge"
  }
}
```

### E3/DC storage system via Modbus TCP (`e3dc_modbus`)

An E3/DC can take part in two ways, independently: as the **grid meter** (this
section) and as a **read-only device** that shows its PV, battery, inverter and
grid on the dashboard ([below](#e3dc-as-a-read-only-device)). Either, both or
neither. The EMS never writes to an E3/DC in any role: every request is a Modbus
read, there is no write path, and the E3/DC's own battery and inverter stay
under the E3/DC's own control.

As grid meter it reads the grid power the E3/DC measures at its root power meter
(register 40074 of the E3/DC Simple Mode mapping). The sign already matches the
EMS convention (negative = feed-in), so nothing is inverted. It is selectable
like every other grid meter; with a Shelly or another meter as grid meter, the
E3/DC can still be shown as a device.

**The read runs in the control loop's own cycle.** Each cycle reads the E3/DC
when the grid value is needed, so the poll interval is the loop interval
(`loop_interval`, including a runtime change of it) and every cycle works on its
own reading; nothing is read in between and no reading is handed to the control
loop twice. When the same E3/DC is also shown as a device, the device tile uses
that same reading over the same connection, so a cycle costs one request for
both (plus one for the inverter block the tile needs). A failed read is reported in grid-meter health at once
and the last good value is kept, exactly as for the HTTP meters; before the
first successful read that value is the same 0 W placeholder every grid meter
starts with. While the E3/DC stays unreachable, retries back off (1, 2, 4 … at
most 30 seconds) and the cycles in between do not wait on the network. A read
that does reach the network waits on a 2-second timeout for connecting and for
each answer, like the timeout an HTTP meter waits on.

**The E3/DC keeps regulating its own battery.** It controls its storage
towards zero at the same grid connection this meter reads. The EMS then
regulates the Zendure devices against a grid value that the E3/DC is moving at
the same time, and two controllers chasing one set point can work against each
other. Watch the first days of operation; this combination has not been tested
on real hardware.

| Field | Default | Meaning |
| --- | --- | --- |
| `ip` | required | Address of the E3/DC in the local network. Modbus only answers from the same subnet. |
| `port` | `502` | Modbus TCP port set on the device. |
| `unit_id` | `1` | The device ID ("Gerät") on the device's ModBus TCP page, `0`–`255`. |

The register address offset is detected at every connect from the E3/DC magic
word rather than configured, because the vendor manual states that it differs
between Modbus implementations.

Modbus TCP has to be switched on at the device, and it takes **two** switches:
*Smart-Funktionen › Smart Home › Funktion Modbus*, then, one page to the right,
**ModBus TCP** with its own on/off switch and protocol `E3DC` (not `SUN_SPEC`).
With only the first switch on, port 502 stays closed. A device in SunSpec mode
is reported as such rather than as a missing device.

The Admin network scan finds an E3/DC once both switches are on: it reads the
magic word on port 502 with unit ID 1 and offers the system as grid meter and
read-only device ([Admin discovery](admin-discovery.md)). A system set to
another unit ID is not found and is entered by hand.

Example:

```json
{
  "grid_meter": {
    "type": "e3dc_modbus",
    "ip": "192.0.2.60"
  }
}
```

`emsctl grid-meter test` and `emsctl diagnose --hardware` read the device
through the same session code. Measurements, register semantics and what has
and has not been proven are recorded in
[e3dc-modbus-interface.md](e3dc-modbus-interface.md).

### E3/DC as a read-only device

A `devices[]` entry of type `e3dc_modbus` shows the E3/DC on the dashboard as
its own tile: PV power and the DC power of its two strings, battery power and
state of charge, inverter AC power (the three phases of its built-in inverter),
and its grid power. The tile is
marked *Telemetry only* and counts in the house totals (PV, battery, inverter
output), so the flow picture, the energy statistics and the InfluxDB history
include the E3/DC. The average SOC on the dashboard is a plain mean over all
batteries, so a large E3/DC battery weighs no more than a small Zendure pack.

It is **never a controlled device**. It is not part of the control loop's
device set, gets no runtime-state entry, no output limit, no SOC, winter or
full-charge handling, and no write of any kind. A config whose only enabled
device is an E3/DC does not start the EMS: there has to be at least one Zendure
device to control.

| Field | Default | Meaning |
| --- | --- | --- |
| `name` | required | Config name; shown on the dashboard, unique among all devices. |
| `type` | required | `e3dc_modbus`. |
| `ip` | required | Address of the E3/DC. No serial number is needed. |
| `port` | `502` | Modbus TCP port. |
| `unit_id` | `1` | Modbus device ID, `0`–`255`. |
| `enabled` | `true` | `false` hides the device and stops reading it. |

The device is read in the same cycle as the grid meter. If the grid meter is
the same E3/DC (same `ip`, `port` and `unit_id`), both normally share one
reading. A failed read — or an inverter block the E3/DC does not answer — shows
the tile offline with its last known values and leaves that cycle out of the
energy statistics, and a device that has never answered does not count in the
average SOC; the grid meter's own reading is never affected by the inverter
block.

```json
{
  "devices": [
    {"name": "WR1", "ip": "192.0.2.10", "sn": "EXAMPLE0000001"},
    {"name": "E3DC", "type": "e3dc_modbus", "ip": "192.0.2.60"}
  ],
  "grid_meter": {"type": "e3dc_modbus", "ip": "192.0.2.60"}
}
```

In the Admin console, the guided setup adds this device automatically when the
E3/DC is chosen as grid meter, and says so in the preview; **Settings &
devices** → **Devices** has **E3/DC** under **Add a device**, and an E3/DC
device card with its name, host or IP, port, Modbus unit
ID and **Enabled** switch.

### Inverter read by an OpenDTU (`opendtu_http`)

A `devices[]` entry of type `opendtu_http` reads one inverter an
[OpenDTU](https://www.opendtu.solar/) reaches, over the OpenDTU's local web API,
without an MQTT broker. Every 5 seconds, on a thread of its own, it sends one
`GET /api/livedata/status?inv=<serial>` and takes:

- the AC power (`AC["0"].Power`) as the inverter's output,
- each string's power (`DC["0"].Power`, `DC["1"].Power`, …) as `solar1`,
  `solar2`, … and their sum as the PV power,
- `limit_absolute` as the inverter's limit, shown read-only; `-1`, the
  OpenDTU's word for a limit it cannot compute, is left out.

The control loop only takes the last result, so a slow or unreachable OpenDTU
never holds a cycle up; a result older than 30 seconds counts as no read. The
tile is marked *Telemetry only*, counts in the house totals like an external
device and has no battery. The device is **offline** while the OpenDTU does not
reach the inverter (`reachable` false, at night), while its last answer from the
inverter is older than `max_age_seconds` (`data_age`), or while the OpenDTU
does not answer; an offline device counts 0 W, not its last values. An inverter
the OpenDTU does not reach after it last fed at most 25 W, as at dusk, has
measured that 0 W, so the energy statistics go on through the night. One the
OpenDTU loses while it fed more, a radio link gone in daylight, and the other
two cases leave the cycle unmeasured, as any device that is not read does. A request that fails backs off (1, 2, 4 … at most
30 seconds). The EMS only ever sends `GET`; it never sets the limit, and like
an E3/DC the device is **never a controlled device**.

The history writes it as `zendure_device` with `device=<name>` and
`source=read_only`, with only what the inverter reports: `output`, `solar`,
one `solarN` per string (at most four), and `output_limit` when known;
`available=false` while offline. A series written by the MQTT mapping under the
same device name therefore goes on. Remove that mapped device from the EMS when
the OpenDTU is read this way; read both ways at once, its output and PV count
twice in the house totals.

| Field | Default | Meaning |
| --- | --- | --- |
| `name` | required | Config name; shown on the dashboard, unique among all devices. |
| `type` | required | `opendtu_http`. |
| `ip` | required | IPv4 address or host name of the OpenDTU, without a scheme, port or path. |
| `serial` | — | The inverter's serial as the OpenDTU shows it. Without it the OpenDTU must list exactly one inverter, whose serial the EMS then asks it for. |
| `port` | `80` | The OpenDTU's web port. |
| `max_age_seconds` | `60` | How old the OpenDTU's last answer from the inverter may be, `5`–`3600`. |
| `enabled` | `true` | `false` hides the device and stops reading it. |

Reading works without a password as long as **Allow read-only access** is on in
the OpenDTU's security settings; otherwise the OpenDTU answers `401` and the
device stays offline with `event=opendtu_http_read_error`.

```json
{
  "devices": [
    {"name": "WR1", "ip": "192.0.2.10", "sn": "EXAMPLE0000001"},
    {"name": "TSUN OpenDTU", "type": "opendtu_http", "ip": "192.0.2.70", "serial": "116491234567"}
  ]
}
```

In the Admin console, **Settings & devices** → **Devices** has an **Add an
OpenDTU inverter (read only)** button under the devices, and a card with its
name, the OpenDTU's address, the inverter's serial number, port, maximum age and
**Enabled** switch. The network search finds an OpenDTU on port 80 whose
read-only access is on and offers each inverter it reads, with its serial
([Admin discovery](admin-discovery.md)).

### Inverter read by an AhoyDTU (`ahoydtu_http`)

A `devices[]` entry of type `ahoydtu_http` reads one inverter an
[AhoyDTU](https://github.com/lumapu/ahoy) reaches, over the AhoyDTU's local web API, the
way an `opendtu_http` entry reads an OpenDTU's. It is written for **AhoyDTU
0.8**: it asks `GET /api/inverter/list` once for the inverter's position (by
`serial`, else the only inverter switched on), then every 5 seconds
`GET /api/index` for whether the inverter answers (`is_avail`) and when it last
did (`ts_last_success` against the AhoyDTU's clock `ts_now`), and while it
answers `GET /api/inverter/id/<id>` for:

- the AC power (`ch[0]`, `P_AC`) as the inverter's output,
- each input's DC power (`ch[1]`, `ch[2]`, …, `P_DC`) as `solar1`, `solar2`, …
  and their sum as the PV power,
- `power_limit_read` (%) of `max_pwr` (W) as the inverter's limit, shown
  read-only; a share that is 0 or above 100 % is left out.

Offline, measured 0 W at dusk, back-off, the tile and the history are as for
an [OpenDTU](#inverter-read-by-an-opendtu-opendtu_http), with
`event=ahoydtu_http_read_error`. An AhoyDTU without a clock (`ts_now` 0)
cannot say how old its answer is, so the device stays offline until it has
one. AhoyDTU's API needs no password for reading. **AhoyDTU 0.9**, released
in December 2026, answers in another shape and has no `/api/index`; the device
then stays offline with a message that only 0.8 is read so far. The EMS only
ever asks these three paths: AhoyDTU also restarts and resets on some `GET`
paths, which it never sends.

| Field | Default | Meaning |
| --- | --- | --- |
| `name` | required | Config name; shown on the dashboard, unique among all devices. |
| `type` | required | `ahoydtu_http`. |
| `ip` | required | IPv4 address or host name of the AhoyDTU, without a scheme, port or path. |
| `serial` | — | The inverter's serial as the AhoyDTU lists it. Without it the AhoyDTU must list exactly one inverter that is switched on. |
| `port` | `80` | The AhoyDTU's web port. |
| `max_age_seconds` | `60` | How old the AhoyDTU's last answer from the inverter may be, `5`–`3600`. |
| `enabled` | `true` | `false` hides the device and stops reading it. |

In the Admin console, **Add a device** → **AhoyDTU** under
**Settings & devices** → **Devices** adds its card, with the same fields as an
OpenDTU's.

### APsystems EZ1 (`apsystems_ez1`)

A `devices[]` entry of type `apsystems_ez1` reads one APsystems EZ1
microinverter over its local API. Switch **Local Mode** on in the APsystems
app first; the EZ1 then answers on port 8050. Every 5 seconds, on a thread of
its own, it sends `GET /getOutputData` and takes the power of the two inputs
(`p1`, `p2`) as `solar1` and `solar2`, and their sum as both the PV power and
the output: the EZ1 reports no AC power of its own, and the APsystems app
shows the same sum. An answer without `"message": "SUCCESS"` is no reading.

The EZ1 is powered by its panels and stops answering at dusk. A connection it
refuses or lets time out after it last fed at most 25 W has measured that
0 W, so the energy statistics go on through the night; silence while it fed
more, and any other failed read, leave the cycle unmeasured
(`event=apsystems_ez1_read_error`). So does silence before it has answered
once since the EMS started, as a wrong address or Local Mode switched off
look the same: after a start at night the EZ1 counts as unmeasured until it
answers in the morning, and `diagnose` then warns that it could not be
read. The tile and the history are as for an
[OpenDTU](#inverter-read-by-an-opendtu-opendtu_http), without a limit. The
EZ1's setters (`/setMaxPower`, `/setOnOff`) are `GET` requests too; the EMS
never sends them.

| Field | Default | Meaning |
| --- | --- | --- |
| `name` | required | Config name; shown on the dashboard, unique among all devices. |
| `type` | required | `apsystems_ez1`. |
| `ip` | required | IPv4 address or host name of the EZ1, without a scheme, port or path. |
| `port` | `8050` | The EZ1's local API port. |
| `enabled` | `true` | `false` hides the device and stops reading it. |

In the Admin console, **Add a device** → **APsystems EZ1** under
**Settings & devices** → **Devices** adds its card: name, address, port and
**Enabled** switch.

### PV inverter read over SunSpec (`sunspec_modbus`)

A `devices[]` entry of type `sunspec_modbus` reads one PV inverter through the
SunSpec models it serves over Modbus TCP, as SolarEdge, Fronius, KOSTAL and
SMA inverters do (SMA at unit ID 126, once *SunSpec* is switched on under its
Modbus settings). The EMS finds the `SunS` marker at register 40000, 0 or 50000,
follows the model chain at `unit_id` to the first inverter model (101 to 103,
which carry their points with scale factors, or 111 to 113, which carry them
as floats) and to model 160 where the inverter serves it. Every 5 seconds, on
a thread of its own, it takes:

- the AC power (`W`) as the inverter's output,
- the PV power: each MPPT input's DC power from model 160 as `solar1`,
  `solar2`, … and their sum, else the inverter model's DC power (`DCW`); an
  inverter that reports neither has its AC power stand for its PV, as
  everything a PV inverter puts out came from its panels, and the history then
  records no `solar` for it,
- the lifetime energy (`WH`), the temperature (the heat sink's `TmpSnk`, else
  the cabinet's `TmpCab`; SolarEdge publishes only the heat sink and leaves the
  cabinet at 0, so a 0 counts as not reported) and the operating state (`St`),
  which `diagnose` names.

Inputs a hybrid inverter lists in model 160 for its battery (`StCha`,
`StDisCha`, a Fronius GEN24's inputs 3 and 4) are not PV and are left out; a
hybrid's battery is not read; a hybrid that charges it from the grid reports
a negative AC power, which is shown as it is. An inverter at rest (off,
sleeping, standby) that leaves its AC power unreported has produced 0 W, as at
night; one that runs without reporting it is a failed read. The models are
looked up once and again after a failed read. The control loop only takes the last
result, so a slow or unreachable inverter never holds a cycle up; a result
older than 30 seconds counts as no read, and an offline device counts 0 W, not
its last values. A failed read backs off (1, 2, 4 … at most 30 seconds). The
client underneath can only read: like an E3/DC the device is **never a
controlled device**, and the EMS sets no limit on it.

**One connection per inverter.** A SolarEdge inverter accepts a single Modbus
leader. Everything the EMS reads at one address and port, a
[SunSpec grid meter](#sunspec-meter-via-modbus-tcp-sunspec_modbus) such as the
meter a SolarEdge serves after its own models, and the inverters behind a
leader at other unit IDs, is read over one connection, one request after the
other, each naming its unit ID. The address is compared as written, so name
the device alike in each entry: a host name and its IP address make two
connections. A request waits for the one before it at most 3 seconds; the grid
meter's read that waits longer keeps its last value for that cycle and leaves
the connection open. No other program may hold a Modbus connection to such an
inverter while the EMS reads it. `emsctl diagnose` and the Admin console's
network search open a connection of their own, which such an inverter may
refuse while the EMS runs; the search then does not find it.

The history writes it as `zendure_device` with `device=<name>` and
`source=read_only`, with only what the inverter reports: `output`, `solar`
when the inverter reports its PV, and one `solarN` per MPPT input (at most
four); `available=false` while offline.

| Field | Default | Meaning |
| --- | --- | --- |
| `name` | required | Config name; shown on the dashboard, unique among all devices. |
| `type` | required | `sunspec_modbus`. |
| `ip` | required | IPv4 address or host name of the inverter. |
| `port` | `502` | Modbus TCP port. |
| `unit_id` | `1` | Modbus unit ID that serves the inverter model: KOSTAL 71, SMA 126. |
| `enabled` | `true` | `false` hides the device and stops reading it. |

Modbus TCP has to be switched on in the inverter first:

- **SolarEdge:** Modbus TCP in the inverter's communication settings
  (SetApp); usually port 1502, unit ID 1.
- **Fronius:** Modbus TCP in the inverter's web interface, *SunSpec Model
  Type* int + SF or float, both are read; the inverter at unit ID 1 (its meter
  answers at 200).
- **KOSTAL Plenticore:** port 1502, unit ID 71, and *Settings ›
  Modbus/Sunspec (TCP)* set to *big-endian (ABCD) Sunspec*.

```json
{
  "devices": [
    {"name": "WR1", "ip": "192.0.2.10", "sn": "EXAMPLE0000001"},
    {"name": "SolarEdge", "type": "sunspec_modbus", "ip": "192.0.2.71", "port": 1502}
  ]
}
```

In the Admin console, **Settings & devices** → **Devices** has an **Add a
SunSpec inverter (read only)** button under the devices, and a card with its
name, address, port, unit ID and **Enabled** switch. The network search asks
port 502, and 1502 where 502 finds nothing, for SunSpec models and offers each
inverter it finds as a read-only device ([Admin discovery](admin-discovery.md)).

### Marstek Venus battery (experimental)

A Marstek Venus (E, A, D, C) is reached over the Marstek Local API: JSON over
UDP, switched on in the Marstek app (API feature and its UDP port, 30000 by
default). Without more, the EMS only reads it -- state of charge, PV, battery
and grid-side power -- and shows it beside the controlled devices. With
`"capabilities": {"write_output_limit": true}` it becomes a device the EMS
regulates like any other, sharing the target with the Zendure devices, while
`system.allow_marstek_control_writes` is set (off by default); with the gate
shut such an entry is only read, so it takes no share of the target.

```json
{
  "type": "marstek_venus",
  "name": "Venus",
  "ip": "192.168.1.60",
  "max_power": 800,
  "battery_kwh": 5.12,
  "capabilities": {"write_output_limit": true}
}
```

| Field | Default | Meaning |
| --- | --- | --- |
| `ip` | required | The battery's address (give it a fixed one). |
| `port` | `30000` | The UDP port set in the Marstek app. |
| `poll_seconds` | `60` | How often the status is read; never below 30 s, as the battery is said to stop answering when asked more often than once a minute. |
| `max_power` | `800` | The most it feeds the house, W. |
| `rated_charge_power_w` | `2500` | The most it charges with, W. |
| `battery_kwh` | `5.12` | Its capacity, for the allocation weights. |
| `min_soc`, `max_soc` | `10`, `100` | The SoC range the EMS keeps it in. |
| `capabilities.write_output_limit` | `false` | Control it, behind the Marstek gate. |

A target goes out as `ES.SetMode` in `Passive` mode: the power (negative
charges) and a countdown of 60 s, renewed every 30 s while the EMS commands
the battery. What a battery does when a countdown ends is not documented, so
whenever the EMS may no longer command it -- control or the device switched
off, its role keeping it from output -- and on a clean stop, the EMS hands it
back to its own `Auto` mode, and sends it nothing more until it may command it
again; the end of a charge the EMS sends while it may not is the hand-back. A new target is sent at most every 10 s, the
status is read again 5 s after it but never sooner than 30 s after the last
read, and every request waits 1 s after the previous one. The Local API document does not say which sign
charges: the EMS follows the community's reading (negative charges, a
positive `bat_power` is a charge, a positive `ongrid_power` a draw from the
grid), which is not confirmed on a battery yet. None of the Zendure state
care -- AC role, Max-SoC, `minSoc`, bypass, device settings -- reaches a
Marstek battery.

### Anker SOLIX battery (experimental)

An Anker SOLIX Solarbank Max AC, Solarbank Max, XE AC, XE or Solarbank 4
E5000 Pro is reached over Modbus TCP, switched on in the Anker app (the
device's communication settings; port 502, unit 1). Anker publishes the
register map these models share. Without more, the EMS only reads it -- state
of charge, PV, battery power and what its grid-tie port feeds or draws -- and
shows it beside the controlled devices. With
`"capabilities": {"write_output_limit": true}` it becomes a device the EMS
regulates like any other while `system.allow_anker_control_writes` is set
(off by default); with the gate shut such an entry is only read.

```json
{
  "type": "anker_solix",
  "name": "Solarbank",
  "ip": "192.168.1.61",
  "max_power": 800,
  "battery_kwh": 5.0,
  "capabilities": {"write_output_limit": true}
}
```

| Field | Default | Meaning |
| --- | --- | --- |
| `ip` | required | The battery's address (give it a fixed one). |
| `port`, `unit_id` | `502`, `1` | Modbus TCP port and unit. |
| `poll_seconds` | `5` | How often the status is read; never below 5 s. |
| `max_power` | `800` | The most it feeds the house, W. |
| `rated_charge_power_w` | `1200` | The most it charges with, W. |
| `battery_kwh` | `5.0` | Its capacity, for the allocation weights. |
| `min_soc`, `max_soc` | `10`, `100` | The SoC range the EMS keeps it in; the device's own charge and discharge limits narrow it. |
| `capabilities.write_output_limit` | `false` | Control it, behind the Anker gate. |

Before its first target the EMS sets the operating mode (register 10064) to
third-party control and notes the mode it found; a target is the signed power
setpoint (10071: negative charges, positive discharges), sent at most every
2 s and renewed every 30 s. The battery takes what it can of a setpoint, so
the EMS sends it as the loop gives it, as Anker's own integration does. When
the device still reports another mode 20 s after the EMS set it, the next
target sets third-party control again. Anker keeps the setpoint in RAM,
so writing it often wears nothing, but the battery has no timeout: when the
controller goes, it keeps its last setpoint until a state-of-charge limit,
as a Zendure device keeps its `outputLimit`. So whenever the EMS may no longer
command it -- control or the device switched off, its role keeping it from
output -- and on a clean stop, the EMS writes setpoint 0 and then the mode it
found (self-consumption when it found third-party control), also when the
mode switch went unconfirmed or the first setpoint failed; a refused hand-back
is tried again every 10 s. A battery the EMS never tried to switch is not written to; one it tried to switch is handed back like one it switched. A battery left
in third-party control while the EMS only reads it is named once in the log
(`anker_in_third_party_control`). The EMS writes only these two registers.
None of the Zendure state care reaches an Anker battery, and nothing of this
is confirmed on a real battery yet.

### PV inverter read over its maker's Modbus map

A PV inverter that does not serve SunSpec but publishes its own Modbus
register map is read the same way as a [SunSpec
inverter](#pv-inverter-read-over-sunspec-sunspec_modbus): every 5 seconds on a
thread of its own, over the address's shared Modbus TCP connection (a grid
meter read from the same device uses that connection too), shown read-only
and never controlled. Each kind has its `devices[]` type and its defaults:

| Type | Device | Port, unit ID | Read |
| --- | --- | --- | --- |
| `huawei_sun2000_modbus` | Huawei SUN2000, through an SDongle | `502`, `1` (at the inverter's own Wi-Fi: `6607`, `0`) | Holding registers, 32-bit values high word first: the active power at 32080 (I32, W) as the output, the input power at 32064 (I32, W) as the PV, the first four strings of the count at 30071 from their voltage (I16, 0.1 V) and current (I16, 0.01 A) at 32016 on, the yield at 32106 (U32, 0.01 kWh). |
| `sungrow_modbus` | Sungrow SG string or SH hybrid inverter, through a WiNet-S or its LAN port | `502`, `1` | Input registers as Sungrow's document numbers them (the address one below), 32-bit values low word first: the device type code at 5000 (an SH or an SG by the codes Sungrow lists, an unlisted one in 0x0D00 to 0x0EFF read as an SH), the active power at 5031 (SG, U32, W) or 13034 (SH, S32, W) as the output, the total DC power at 5017 (W) as the PV, MPPT 1 and 2 from their voltage and current at 5011 to 5014 (U16, 0.1 V, 0.1 A), the yield at 5004 (U32, kWh). An SG is read in one request, an SH in two, as the WiNet-S drops requests that come too fast. |
| `victron_gx_modbus` | The PV of a Victron system, through its GX (Cerbo GX, Venus OS) | `502`, `100` | Holding registers of the system service: the DC-coupled PV of the solar chargers at 850 (uint16, W), the AC-coupled PV on the output at 808 to 810 and on the grid side at 811 to 813 (uint16, W), each phase group added up, as three inputs; their sum is the PV and the output. A source the system lacks (0xFFFF or a Modbus exception) is not reported. |

| Field | Default | Meaning |
| --- | --- | --- |
| `name` | required | Config name; shown on the dashboard, unique among all devices. |
| `type` | required | One of the types above. |
| `ip` | required | Host name or IPv4 address of the device. |
| `port` | the kind's | Modbus TCP port. |
| `unit_id` | the kind's | Modbus unit ID. |
| `enabled` | `true` | `false` hides the device and stops reading it. |

Switch Modbus TCP on in the device first: for a Huawei SDongle in the
FusionSolar app, for a Sungrow WiNet-S in the iSolarCloud app where it is
off. Some SDongles answer only a while after a connection is opened; one the
network search does not find can be added by hand. A Huawei that refuses its
string or yield registers is read without them. A hybrid inverter's battery is
not read; an SH's active power holds what its battery gives as well. A Victron
GX is read as the PV of the whole system: where the system has a battery of its
own, part of that PV may go into the battery rather than the house, and the
tile still shows all of it as output. Switch Modbus TCP on under Settings →
Integrations on the GX. In the Admin
console, **Settings & devices** → **Devices** has an add button per kind,
and the network search finds them ([Admin discovery](admin-discovery.md)).

### Config shapes of older releases

v0.11.0 reads only `grid_meter`, with an MQTT meter's connection in
`grid_meter.mqtt`. At its first start it rewrites, once and behind the backup
an auto-upgrade takes, the two older shapes earlier releases also read: a
top-level `shelly` block becomes `grid_meter` (when the config names none) and
goes, and the connection keys an MQTT grid meter kept beside `grid_meter.mqtt`
move into it, where a key the block holds already keeps its value. The log
names each rewrite (`Config shapes older releases read were rewritten`). It
happens at a live start whatever `config_upgrade.on_startup` says, unless that
is `disabled`. A config the EMS may not write keeps its old shape on disk; the
EMS, `emsctl`, `diagnose` and the Admin console read it through the same
rewrite until it is written.

If your meter returns a different JSON structure, please open a GitHub issue
and include the meter type, relevant config, logs, and an anonymized example
payload if possible.

## External Devices over MQTT (`external_mqtt`)

A `devices[]` entry for a device this project reads but does not control: an
inverter or a battery with no local API, or a consumer in the house, whose
values something else — a home-automation system such as FHEM, ioBroker or
Node-RED, a script, or the built-in MQTT mapping — publishes on MQTT.

It is the MQTT telemetry path, not a second one. The entry names a broker
profile like any other MQTT device, reaches the same runtime, and appears in the
dashboard as the same read-only tile a Zendure MQTT device without a write
method gets.

**Only devices the hardware catalog lists.** The catalog
(`ems/zendure_mqtt/external_catalog.py`) is a whitelist: each entry fixes how
the device's topics are built and what the payload behind each key it names
means. A device is read, discovered and offered only when the catalog lists it;
a topic of any other shape is never read and never offered, because nobody can
say what its payload is. Both its entries are this project's own namespaces: the
bridge publishes into them, so the payload is fixed here rather than by a
manufacturer, and any device a bridge can read fits.

| Device | `mqtt.topic_family` | Topics |
|---|---|---|
| Any device a bridge publishes into the project namespace | `ems_solarflow` | `ems-solarflow/<id>/<key>` for one value, `ems-solarflow/<id>/state` for several |
| A consumer in the house: a washing machine, a heat pump, a metered plug | `ems_consumer` | `ems-consumer/<id>/<key>` for one value, `ems-consumer/<id>/state` for several |

| Key | Meaning | Unit and range | |
|---|---|---|---|
| `inverterPower` | AC power the device delivers to the house | W, 0 or more | Required |
| `solarPower` | PV power at the device's input | W, 0 or more | Optional |
| `solarPower1` | PV power of input (string) 1 | W, 0 or more | Optional |
| `solarPower2` | PV power of input (string) 2 | W, 0 or more | Optional |
| `solarPower3` | PV power of input (string) 3 | W, 0 or more | Optional |
| `solarPower4` | PV power of input (string) 4 | W, 0 or more | Optional |
| `batteryPower` | Battery power: positive while charging, negative while discharging | W | Optional |
| `batterySoc` | Battery state of charge | %, 0 to 100 | Optional |

An `ems_consumer` device has one key:

| Key | Meaning | Unit and range | |
|---|---|---|---|
| `power` | Power the consumer draws | W, 0 or more | Required |

**A consumer is a part of the house load, never a source.** The grid meter
already measured what it draws, so it joins no total, no validity flag and no
control decision: a silent consumer leaves the energy statistics measured, and
nothing it reports changes a setpoint. The dashboard names it in the live
snapshot (`consumers`, `consumer_total_w`, and `home_other_w`, the house load no
consumer measured), integrates it per day and prices it by the share of the house
the grid supplied at the time: that part costs `energy_savings.price_per_kwh`, the
rest counts as saved at the same price. InfluxDB records it as a `consumer`
point. See [docs/dashboard.md](../dashboard.md#consumers-page).

**A consumer's history follows its device id, not its name.** Its energy, cost
and power history are recorded under its `mqtt.device_id`, so renaming it or
moving it to another broker keeps them; a disabled consumer records nothing and
holds no key. An optional `history_id` (1 to 64 letters, digits, `-`, `_`; on a
consumer only) records them under another key instead. Admin writes it when the operator answers its question on saving:
**Begin anew** gives the consumer a key of its own, and the old values stay
visible as a former consumer; **Take over** gives a new consumer the key of a
removed one, so it continues that consumer's values.

The first segment is the namespace, the second names the device, the third the
key. Topics are case-sensitive: the bridge has to use exactly the namespace and
the keys in the table. A key the table does not list —
`ems-solarflow/<id>/dailyYield`, say — is ignored rather than guessed at.

- **One value per topic.** The payload is a plain number as text: `765`,
  `765.5`, `-55` — ASCII digits with an optional minus sign and decimal point,
  at most sixteen digits on either side. `765 W`, `765,0`, `1e3`, `1_000`, JSON
  or `true` is not a reading.
- **Several values at once.** `state` carries a JSON object with the same keys,
  for example `{"inverterPower": 765, "solarPower": 820, "batteryPower": -55,
  "batterySoc": 42}`. A key it leaves out is simply not reported, a field the
  table does not list is ignored, and a field that is no number in range — a
  JSON number, or text that would be read on its own topic — is skipped while
  the rest of the object is still read.
- **Both forms may be mixed.** Each key keeps its latest value, from whichever
  topic it came, for as long as it keeps arriving: a key that has not arrived
  within `zendure_mqtt.stale_after_seconds` (60 s) is dropped from the device,
  while its other keys keep it online as long as `inverterPower` is among them.
  The history records only the keys a device still sends.
- **Out of range is not a reading.** A negative `inverterPower`,
  `solarPower` or `solarPower1` … `solarPower4`, a `batterySoc` outside 0 to 100 and any value beyond
  ±1,000,000 are dropped. Send `0` rather than a small negative standby value:
  a dropped value is no sign of life either. A device that charges its battery
  from the house has no key for that yet.
- **The sign of `batteryPower` is the dashboard's.** Positive charges, negative
  discharges. Many systems report a battery the other way round; such a value
  has to be negated before it is published.
- **Without `batterySoc` the device has no battery** as far as EMS can tell:
  its tile shows no charge level and the average SoC leaves it out, rather than
  counting an empty battery.

```json
{
  "devices": [
    {
      "name": "Garage inverter",
      "type": "external_mqtt",
      "mqtt": {
        "broker_ref": "local_mqtt",
        "topic_family": "ems_solarflow",
        "device_id": "garage-inverter"
      }
    }
  ]
}
```

`device_id` is the second topic segment, chosen in the bridge: 1 to 64 letters,
digits, `-` or `_` with at least one letter or digit, case-sensitive; a
placeholder such as `redacted` or `your_…` counts as no id. It is required, so
two devices can never
collapse into one tile. A serial number works as well as a name, but — like the
Zendure serials elsewhere in this file — a real one does not belong in anything
you commit or share. The runtime subscribes `ems-solarflow/<device_id>/+` on the
entry's broker and nothing else.

A message that cannot be read leaves the previous values in place, because a
zero would look like a real measurement of nothing. It does not count as a sign
of life either.

**Publish retained, at least every 30 seconds, also when nothing changed.**
Once no readable value has arrived for `zendure_mqtt.stale_after_seconds` (60
seconds by default), the device shows as stale. Its last values stay in the
totals, but the device power stops counting as a measurement, and the energy
statistics skip every sample until it reports again. A bridge that publishes
only on change falls silent at night, when the values stop changing; send them
on a timer instead, the `state` object for instance. Set the retain flag as
well: Admin discovery listens for a few seconds only and finds a device by its
retained values, where it would mostly miss one that sends every 30 seconds. EMS
reads a retained value like any other, so after a restart or a reconnect to the
broker a bridge that has since died still counts with its last values until the
device turns stale. A
device you take away stays on offer in discovery while its retained topics
remain; clear each with an empty retained message.

Development builds read a Kostal Piko as `KostalPiko/<serial>/solarPower` with
`topic_family: kostal_piko`. Nothing reads those topics any more, so such an
entry is refused (`external_mqtt_family_unknown`), and every apply is refused
with it until it is moved or removed. Let the bridge publish the same reading as
`inverterPower` into the namespace under the same device id, use **Search my
network** on the Admin's **Settings & devices** → **Devices** and choose **Use
this connection** on the device it finds: the entry
keeps its name and its switch and becomes an `ems_solarflow` entry. A device
published under another id is another device to EMS; remove the old entry and
add that one.

**It is never written to.** The type has no control path: an entry carrying
`capabilities.write_output_limit: true` is refused, and such an entry reaches neither
the HTTP control list nor the MQTT one; the AC-charge diagnosis lists it as
refused, telemetry only. Reading a
device does not make it controllable, and an installation whose only devices
are of this type has nothing for the control loop to do.

**What it changes, and what it does not.** Its values reach the dashboard tiles
and totals — PV, inverter output, battery power, average SoC, house load — and
the energy statistics the dashboard keeps. InfluxDB Analytics records it as a
`zendure_device` series tagged `source=read_only`, as it does a Zendure MQTT
device without a write method, with `available=false` while its reading is
stale, and counts what it delivers in its house load and `house_other` the way
the dashboard does while it reads. The control loop never sees them: a
device that is only read is not among the devices the target is distributed
over, so no PV-first weighting, winter policy, full-charge assist or AC charge
ever involves it. It changes the control only the way any appliance in the house
does, through the grid meter. What it feeds in lowers the measured import, and
EMS supplies that much less; a battery charging from the house raises it, and
EMS supplies more, so the controlled batteries end up charging the external one.
**An external battery that regulates itself to zero against the same meter is a
second controller.** Both react to the same deviation, so the two can overshoot
or push energy back and forth, and EMS cannot prevent that, because it never
commands the device. Run such a battery on a schedule, or against a meter of its
own.

**What is refused, and why.** Each of these fails quietly if it is allowed
through, so each is an error rather than a warning:

| Refused | Code | Because |
|---|---|---|
| A `topic_family` the catalog does not list | `external_mqtt_family_unknown` | Its payload is unknown |
| A missing `mqtt.device_id`, or a placeholder such as `redacted`, `your_id` or `---` | `external_mqtt_device_id_missing` | It is the topic segment that names the device |
| An `mqtt.device_id` with `/`, `+`, `#` | `mqtt_route_segment_invalid` | It would widen the subscription |
| An `mqtt.device_id` with any other character than letters, digits, `-`, `_`, or longer than 64 | `external_mqtt_device_id_invalid` | The catalog reads no topic with such a segment, so the device would stay dark |
| An `mqtt.topics` list (the shape of earlier development builds) | `external_mqtt_topics_unsupported` | The catalog fixes the topics; a configured list would be read by nothing |
| A `history_id` on an entry that is no consumer, or one with any other character than letters, digits, `-`, `_` | `external_mqtt_history_id_invalid` | It names where a consumer's energy and power history is recorded, and becomes a part of its history series |
| A Zendure cloud broker profile | `external_mqtt_cloud_broker` | The cloud never carries such a device, and its sessions only deliver the account's own topics |
| A `broker_ref` naming no configured profile | `broker_ref_unknown` | The device would end up on no broker at all |
| The same device twice, on one broker or on two | `external_device_duplicate` | Both entries would read one device and count it twice |
| A missing `name` | `name_missing` | The name is the runtime identity key |
| A `zendure_mqtt` entry naming a catalog family | `topic_family_external_device` | It would read nothing it names, and carry battery and control settings a catalog device has no use for |

`python3 emsctl.py diagnose` reports each of them. Its MQTT runtime section
repeats a code with a `zendure_mqtt_` prefix (`zendure_mqtt_external_mqtt_family_unknown`,
for example), and its broker-profile check reports an unknown profile as
`zendure_mqtt_broker_ref_unknown`. A broker profile that is disabled or
incomplete is refused for such an entry as for any MQTT device, with the same
message Setup gives for any device. Where an external device's own entry or
its broker profile blocks a Maintenance apply, the page says what it can change
there -- name, switch, connection, removal -- and that everything else is
changed in `config.json`.

**Found by discovery, adopted in Setup and Maintenance.** Admin discovery
subscribes to each catalog entry's topics on every local broker it finds and
offers a device once it has seen a readable required key from it —
`inverterPower`, for a consumer `power` — on its own topic or inside `state`, as
a read-only device. One that publishes only the optional keys is not offered. The payload rules are the runtime's own, so
nothing is offered that would then stay dark. Setup
and Maintenance adopt it like any other discovered device. The entry they write
holds its name, `"enabled"` (true unless switched off before applying) and the
`mqtt` block above plus the broker's
`source`; everything but the name comes from the server's own discovery result
rather than from the browser, and there are no common device values — no power limit, SoC
limit or winter policy, which mean nothing for a device that is only read. A
Maintenance row takes only an offer of its own kind: a Zendure row naming a
catalog device's offer is refused before anything is merged.

**An installed entry takes the edits every device has, and no others.** The
maintenance page renames it, switches it on or off (off: kept, but neither read
nor shown nor counted), moves it to another broker with **Use this connection** and
removes it -- and writes everything else back unchanged rather than treating it
as the nearest kind it knows. A move is accepted only for a proposal the server
resolved from current discovery that names the same catalog family and device
id or, for an entry of a retired family, names the successor family and the
same id, which the move then writes as the entry's family. The new broker
profile is provisioned as for any adopted connection, local only. **Remove**
names the entry by the server-issued reference described below
(`removed_external` in the draft), and only that takes it out; a reference that
names no installed entry is refused (`external_mqtt_device_not_installed`), and
so is a draft that both keeps and removes it. The browser only says which installed
entry stays, and says it by a reference the server issued with the draft rather
than by name, because the browser view masks some names: whatever it sends as
the entry is ignored. A draft row whose reference names no installed external
entry and no current discovery offer, or one another row already names
(`external_mqtt_device_not_installed`), is refused, and so is a draft that leaves
an installed external entry out without that removal, marks it removed or edits
it as another kind (`external_mqtt_device_read_only`). The page validates the entry by the rules
above, not as a Local API device. Everything else on that page stays editable beside it.

Staleness, broker profiles, credentials and TLS work exactly as they do for
every other MQTT device; see the section below.

## Built-in MQTT broker and MQTT mapping

Both are switched and edited only in the Admin Console
([user guide](../user/admin/mqtt-mapping.md)); `config.json` holds no key for
them. The EMS sees the broker as an ordinary local MQTT profile.

| File | Owner | Content |
| --- | --- | --- |
| `config/mqtt/broker.json` | Admin | `enabled` (default `false`; a missing file is off, an unreadable one unknown), `port`, `anonymous`, `accounts[]` (`name`, `credentials_ref`, `topic_prefix`, `bridge`, `zendure`), `grid_meter_account` |
| `config/mqtt/mappings.json` | Admin (validated by `mqtt_mapping/config.py`) | `schema_version: 1`, optional `publish_interval_seconds` (5–30, default 15), `devices[]` with `id`, `label`, `enabled`, `broker_ref` and `values` keyed by the catalog keys; optional `brokers` (see below) |
| `config/secrets/` | Admin credential store | account passwords, encrypted; config backups carry them with their key |
| `<install>/mqtt/` | rendered by the Admin | `compose.yml` (project `ems-mqtt`), `broker/` (`mosquitto.conf`, `acl`, `passwd`; mode 0700, the files 0600), `mapping/mapping-credentials.json` (0600; only the brokers the active mappings read), `data/` |
| `data/mqtt-mapping/status.json` | the mapping service | non-authoritative status per device and source; the only directory the mapping container may write |

A mapping's `broker_ref` names the built-in broker (`ems-mqtt`), a Local MQTT
profile of `config.json`, or a broker `mappings.json` remembers under
`brokers`: `{"<ref>": {host, port, tls, tls_insecure, credentials_ref}}`, never a
secret. The Admin writes that section on every save: it holds exactly the
brokers a mapping reads that are neither built in nor a profile, named
`broker-<host>-<port>`. Their `credentials_ref` names an account of the
discovery credential pool (`mqtt-discovery-<ref>.json`), the same pool Find
devices tries, so adding the published device through discovery gives EMS a
profile of its own by the usual staging. The broker list behind the mapping
(`GET /api/discovery/mqtt-mapping/brokers`; `POST …/brokers/search`, `check`,
`account`, `manual`) checks a broker with one MQTT CONNECT per account: its
own account first, then anonymously, then each pool account, since
discovery's listening cannot tell a refused account from a quiet broker. A TLS
broker whose certificate does not verify is reported as untrusted, never
accepted unchecked unless the operator says so. A check or a new account on a
remembered broker rewrites its `credentials_ref` and renders the mapping's
credentials again.

An ems-solarflow id belongs to one broker. The editor refuses a new mapping
whose id discovery saw published on another broker that no EMS device of that
id was added through (`mqtt_mapping_device_id_taken`, with `params` `id` and
`where`); a saved one is only named. The broker an EMS device was added
through does not block, published or not: that is how a device moves, and Find
devices then offers Use this connection.
The view's `taken_ids` maps each broker ref to the ids other brokers have, so
the guide never proposes one. The EMS telemetry runtime listens on each local
broker it reads for the external devices added through another one: their
snapshots stay scoped to their own broker, and a copy elsewhere is reported,
while it is fresh, in the MQTT status as `second_sources` and by diagnose as
`external_device_second_source`.

A mapping source is `{topic, format: number|json, path, factor, invert,
negative: keep|zero, max_age_seconds: 10–900}`. A value is the sum of its
sources, battery power optionally charge minus discharge, and must pass the
catalog's own `readings()` rule; a device publishes only while every source is
fresh. Source topics under `ems-solarflow/`, `iot/` and `Zendure/` are refused.

Accounts `ems`, `ems-mapping` and `ems-admin` are internal. In every mode,
`ems-solarflow/#`, `iot/#`, `Zendure/#`, `/#` and the topic of an MQTT grid
meter on this broker are denied to anonymous clients and to accounts without
the matching option. A grid meter counts as on this broker through the built-in
profile, or through another profile or inline settings naming this host (its
address, `localhost`, `host.docker.internal` or `ems-mqtt-broker`) and the
broker's port. The Admin watches `config.json`: within two seconds of any write
(Setup, Maintenance, a System Build, a Guided Upgrade) it renders the files
again and reloads a running broker whose ACL changed, so a meter saved after
the switch is protected at once; with the broker off it still renders the
mapping's broker credentials. The grid meter account cannot be `devices`, and
needs the `bridge` or `zendure` option when its topic lies in that tree; until
it has it, the topic stays closed to the meter. The EMS reads a protected grid
meter as `ems` (the built-in profile) or as the meter's own account; any other
account, and an anonymous client, is denied the topic, which the broker's view
reports as `mqtt_broker_grid_meter_reader_denied`. A change cannot give
`devices` the `zendure` option or the grid meter; a `broker.json` that already
does still loads, renders and stops, with the right left out and named in the
broker's view.

An account with the `zendure` option has no `#` grant of its own: it reads
`iot/#` and `Zendure/#` and writes only `iot/+/+/properties/report`, replies
(`iot/+/+/+/+/+/#`), the four-level state topics `Zendure/+/+/+` and `/#`. The command topics
`iot/+/+/properties/write` and `iot/+/+/function/invoke` are written by `ems`
alone (`EMS_COMMAND_TOPICS` in `ems/zendure_mqtt/builtin_broker.py`); `devices`
cannot take the option.

Both containers run as the Admin's user ID (never root: the Admin refuses to
render for uid 0) with `read_only`, `cap_drop: [ALL]`, `no-new-privileges`,
`pids_limit: 64` and a memory limit (96 MB broker, 128 MB mapping, `/tmp` a
small tmpfs). Mosquitto keeps at most 32 MB for messages (`memory_limit`) and
1000 queued messages per client. Config backups carry both JSON files (kinds
`mqtt_broker_config`, `mqtt_mapping_config`) and the account passwords (kind
`credential_store`); a config restore in the Admin Console renders and applies
them as its last step.

## Zendure MQTT Telemetry and Control

Telemetry from one or more MQTT brokers. The feature is **always on** and has
no enable toggle: a broker runs as soon as its host is configured (a Zendure
cloud broker additionally needs a stored runtime credential), and without any
broker the runtime is simply inactive — never a config error. A legacy
top-level `zendure_mqtt.enabled` key in existing configs is ignored;
per-profile `enabled` flags under `brokers` still apply. Telemetry is read-only
by default: telemetry-only devices (`capabilities.write_output_limit=false`)
never publish and never write `outputLimit`. Publishing happens for control
devices — those with `capabilities.write_output_limit=true`, a supported write
method and an enabled write gate — see
[Zendure MQTT output control](#zendure-mqtt-output-control)
below. A discovered device is controllable only where an **exact supported
hardware model** resolves to a verified write method, its **broker profile
source** is a proven carrier for that route, and the write address is complete;
a topic family or hardware generation alone never authorizes writes, and
unknown or conflicting model evidence stays telemetry-only.

Each MQTT device names exactly one broker profile via `mqtt.broker_ref`. There
is no fallback and no implicit runtime priority: a device assigned to a broker is
only ever satisfied by that broker's telemetry. Define profiles under
`zendure_mqtt.brokers` so mixed installs are explicit:

```json
{
  "zendure_mqtt": {
    "stale_after_seconds": 60,
    "brokers": {
      "zendure_cloud": {
        "enabled": true,
        "source": "zendure_cloud_mqtt",
        "host": "mqtteu.zen-iot.com",
        "port": 8883,
        "tls": true,
        "tls_insecure": true,
        "credentials_ref": "zendure-cloud"
      },
      "local_mqtt": {
        "enabled": true,
        "source": "local_mqtt",
        "host": "192.168.20.10",
        "port": 1883
      }
    }
  },
  "devices": [
    {
      "name": "INV_1",
      "type": "zendure_mqtt",
      "enabled": true,
      "serial_number": "…",
      "mqtt": {
        "broker_ref": "zendure_cloud",
        "topic_family": "zensdk_ha_scalar",
        "device_id": "…"
      },
      "capabilities": { "read_power": true, "read_soc": true, "write_output_limit": false }
    }
  ]
}
```

The Admin's guided setup and **Settings & devices** assign new inverters compact
operational names (`INV_1`, `INV_2`, …) across Local API and MQTT transports.
That `name` is the stable key used by runtime state, logs, and the dashboard's
**Devices** and **Control** pages. Model, address, serial/device ID, transport, maximum
power, and hardware generation remain separate metadata. Existing config names
are not migrated automatically, and the proposed compact name can be edited
before saving.

Notes:

- Broker credentials (`username`, `password`, `app_key`, tokens) never live in
  `config.json`. A profile carries a non-secret `credentials_ref` and the secret
  is resolved from the external secret store at runtime. Credentials are never
  returned through status, diagnostics or the Admin UI. This holds for local
  discovery, manual local-broker setup, the Zendure cloud runtime record and
  Maintenance alike.
- A Zendure **cloud** profile needs a Core-resolvable runtime credential record
  (the encrypted `mqtt-<credentials_ref>.json` under `config/secrets/`) holding
  the complete four-field contract — MQTT `username`, `password`, `client_id`
  and `app_key`. The runtime builds the cloud connection from `client_id` and
  its subscriptions from `app_key`, so a record missing or blanking any of the
  four fields is invalid. Setup and Maintenance apply provision this record
  automatically when the config references it: the credentials are fetched
  from the Zendure deviceList (a response lacking any required field is
  rejected), persisted atomically, verified to resolve back to the complete
  contract through the Core resolver, and rolled back from a raw pre-change
  byte snapshot (a rotated — even malformed — record is restored byte for
  byte, a new one removed) if a later apply step fails. Existing records are
  validated through the Core resolver at apply time — file existence alone is
  never trusted. A valid record is reused with no network call by both Setup
  and Maintenance (they share one staging service); a record that no longer
  decrypts or is incomplete is reprovisioned when the Zendure API key is
  saved, and otherwise blocks the apply with the stable
  `credential_provisioning_failed` code (a partly failed rollback additionally
  reports a high-severity `credential_rollback` section naming the affected
  refs, never secret values). Local broker records follow the same contract
  against the discovery credential pool, including in-place rotation when the
  discovered credentials changed; a local `credentials_ref` stands for real
  authentication and must resolve to a complete username/password pair — an
  empty record never downgrades the broker to anonymous access (anonymous
  brokers simply carry no `credentials_ref`). Credential staging and the
  config write run as one serialized apply transaction shared by Setup and
  Maintenance. Should the record be missing at runtime anyway, the broker
  reports `broker_auth_missing` and is never connected (it will not dial the
  cloud broker anonymously).
- An enabled `zendure_mqtt` device must reference a **usable** broker profile:
  the profile must exist, be enabled, carry a host/port and a supported
  `source`, and a cloud profile must have an external credential reference.
  Otherwise config validation blocks with a sanitized code
  (`zendure_mqtt_broker_ref_unknown` / `_disabled` / `_incomplete` /
  `zendure_mqtt_broker_auth_missing`) that never leaks serials, hosts or secrets.
- The broker profile is authoritative for the transport `source` (local vs
  Zendure cloud), which also selects the MQTT write gate. Omit `mqtt.source` on
  the device; a device `source` that contradicts its broker profile is rejected
  (`mqtt_source_mismatch`) so device config can never pick a different gate.
- Disabled broker profiles may exist as long as no enabled device references them.
- `capabilities.write_output_limit=true` opts a device in to **MQTT output
  control** (see below). Without it, the device stays telemetry-only. An enabled
  device whose pinned hardware profile does resolve to a supported write method
  but stays telemetry-only is reported by `diagnose` as
  `zendure_mqtt_control_ready_but_telemetry_only`, so an unnoticed downgrade
  cannot hide as a normal telemetry-only entry.
- Backward compatible: an old single-broker block (top-level `host`/`port` with
  no `brokers`) maps to an implicit `default` broker, and devices without a
  `mqtt.broker_ref` use it. API-only devices need no migration.

### Zendure MQTT output control

A `zendure_mqtt` device with `capabilities.write_output_limit=true` is a
**control** device: it joins the same control loop, target calculation,
distribution and safety gates as API devices. The EMS controller stays the
source of truth for demand, distribution and write decisions; MQTT is a
first-class control transport that builds the write topic and payload.

Output control is enabled per device by capability: it is available where the
pinned hardware profile resolves to a **verified write method** on the device's
**broker source**, decided by the shared helper
`ems.zendure_mqtt.capability.mqtt_output_control_capability`. Admin Setup,
Maintenance and manual entry all create a controllable device for a supported
model without hand-editing `config.json`.

`write_output_limit` is a **capability, not an operator preference**. Admin
derives it from four independent axes — the pinned model, an implemented write
route for that model, a broker source that carries that route, and a complete
write address (`mqtt.product_key` plus `mqtt.device_id`) — and shows it
read-only, so a control-capable inverter is
controlled whenever it is enabled, the same rule a Local API device follows
(which carries no such key at all). Whether a device participates at all is its
`enabled` flag, and that is the only activation authority: a device that cannot
control output is telemetry-only by capability and stays active. Hand-editing
`write_output_limit=false` on a control-capable device remains valid config and
keeps the device telemetry-only, but Admin will re-derive it to `true` when the
Maintenance draft is loaded, where it appears in the preview diff.

Local API, Local MQTT and Zendure Cloud MQTT are **alternative control
transports of the same logical device**. Switching between them preserves the
device's identity, `enabled` state, limits, SoC settings and allocation
parameters; `enabled` is never a capability decision. Whether the new connection
can *control* the device is, however, evaluated per transport: the broker source
is one of the capability axes, so a device moved to a broker whose write route
is unverified stays enabled and becomes a telemetry source, with the reason
shown on its card. See
[Model-Aware Zendure MQTT Power Control](zendure-mqtt-power-control.md#broker-source)
for the source matrix and the machine-readable reasons
(`broker_source_write_unverified`, `broker_source_unknown`).

**Scope of MQTT control.** Output-limit control is supported where the resolved
hardware profile carries an implemented write method: `zensdk_properties_write`
(ZenSDK `properties/write`) or the `legacy_hub_device_automation` /
`legacy_object_device_automation` `function/invoke` automation commands.
Full API state reconciliation — Smart Mode, AC Mode, SoC setting, winter/full-
charge assist — is **API-only** and is not available over MQTT
(`supports_state_reconciliation=False` for MQTT control devices). Some older
Zendure generations and topic families have not been validated on the
maintainer's own hardware; please report anonymized MQTT traces and results.

Each control device must resolve to an explicit, supported **write method**
before it can publish. The pinned `hardware_profile` selects it
(registry: `ems/mqtt_control/zendure_profiles.py`); a topic family never does:

| Hardware profile | Write method | Notes |
| --- | --- | --- |
| SolarFlow 800 / 800 Plus / 800 Pro / 800 Pro 2 / 1600 AC+ / 2400 AC / 2400 AC+ / 2400 Pro / 3000 Mix AC+ / 4000 Mix AC+ | `zensdk_properties_write` | Publishes `{deviceId, messageId, timestamp, properties:{outputLimit}}` to `iot/<productKey>/<deviceId>/properties/write`. Needs `mqtt.product_key`. |
| Hyper 2000 / AIO 2400 | `legacy_object_device_automation` | Publishes a `deviceAutomation` `function/invoke` command to `iot/<productKey>/<deviceId>/function/invoke`; acknowledged on `function/invoke/reply`. Needs `mqtt.product_key`. |
| Hub 1200 / Hub 2000 | `legacy_hub_device_automation` | Same `function/invoke` topic with a scalar watt value; acknowledged on `function/invoke/reply`. Needs `mqtt.product_key`. |
| ACE 1500 / SuperBase V4600 / SuperBase V6400 | `telemetry_only` — **read-only** | Never publishes. |
| none pinned | none — **read-only** | A topic family or hardware generation alone never selects a write method; only the explicit escape hatch below can. |
| none pinned, with explicit topic | `custom_properties_write` | Explicit advanced escape hatch: `mqtt.write_protocol` set to `custom_properties_write` plus an explicit valid `mqtt.write_topic`; publishes the same properties payload to that topic. |

**Telemetry family and write family are separate.** `mqtt.topic_family` names
how a device's *reports* are parsed (`zensdk_ha_scalar`,
`zendure_cloud_scalar`, `legacy_zendure_json`, `legacy_zendure_json_alt`). Every
built-in write method publishes to `iot/<productKey>/<deviceId>/…` regardless of
it, so the observed telemetry family never decides whether a device is
controllable. What a scalar family does *not* carry is a product key — its
topics have no such segment — so a device discovered only through scalar
telemetry has an incomplete write route until the product key is known from the
cloud device list, an existing config or manual entry. That is reported as
`write_target_missing`, not as a transport problem. See
`docs/technical/zendure-mqtt-power-control.md` for the full capability model.

Pin `hardware_profile` to a supported model to make a device controllable;
`mqtt.write_protocol` accepts only the explicit `custom_properties_write` escape
hatch, never a built-in write method name. An enabled control device that does
not resolve to a supported write method (or is otherwise unaddressable) fails
config validation, and startup aborts rather than silently controlling fewer
inverters.

MQTT control writes are gated separately from API writes by transport:

| `system` flag | Default | Gates |
| --- | --- | --- |
| `allow_mqtt_local_control_writes` | `true` | devices on a `local_mqtt` broker |
| `allow_mqtt_zendure_control_writes` | `true` | devices on a `zendure_cloud_mqtt` broker |
| `allow_marstek_control_writes` | `false` | Marstek Venus batteries that opt in to control (experimental, see below) |
| `allow_anker_control_writes` | `false` | Anker SOLIX batteries that opt in to control (experimental, see below) |

The Marstek and Anker gates default off: neither is yet confirmed on a real
battery. The others default on in the template; switch a gate off for read-only
validation of its transport. Configs missing the `system` keys resolve to the
same release defaults (all gates on) at load time, while the simulation/replay
safe config and template placeholder safety force every gate off until real
values are configured.

Both still require the shared precondition (`dry_run=false`,
`simulation_mode=false`, not replay). Control devices take the power command
only — output, and a charge from surplus where the model allows it: they are
excluded from the read-only telemetry runtime and from every state
reconciliation writer. Their telemetry is subject to freshness: a stale or
missing snapshot (broker disconnect / stalled updates) is treated as an
unavailable read, so the controller never acts on disconnected devices.

Mock and in-process broker tests verify EMS integration and broker isolation.
They do **not** prove that every Zendure firmware accepts the generated write
command. Please open a GitHub issue for both successful and unsuccessful device
tests, including model, firmware, topic family and anonymized diagnostics.

## First-Run Validation

Compile:

```bash
python3 -m py_compile ems-solarflow-api-control.py
```

Simulation:

```bash
python3 -B ems-solarflow-api-control.py --simulate --max-cycles 1
```

Live read-only preflight:

```bash
python3 -B ems-solarflow-api-control.py --preflight --dry-run
```

## Live Writes And Validation

The copied template is already configured for normal live standalone control
after you enter real local values and review installation-specific limits:

```json
{
  "system": {
    "dry_run": false,
    "allow_hardware_writes": true,
    "allow_state_reconciliation_writes": true,
    "reconcile_smart_mode": true
  }
}
```

Use this optional staged validation path when you want extra caution:

1. Set `dry_run=true`.
2. Validate telemetry and grid meter readings with simulation, preflight, and
   dry-run.
3. Set `dry_run=false`.
4. Use bounded live runs for first tests and monitor the result.

Example bounded live run:

```bash
python3 -B ems-solarflow-api-control.py --duration 120
```

State reconciliation writes are enabled in the default regulation profile:

```json
{
  "system": {
    "dry_run": false,
    "allow_hardware_writes": true,
    "allow_state_reconciliation_writes": true
  }
}
```

More examples: [configuration-examples.md](../configuration-examples.md).

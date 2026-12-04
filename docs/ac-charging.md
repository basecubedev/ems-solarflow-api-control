# AC Charging From Surplus

> **Video:** [AC Charging from Leftover Solar](https://www.youtube.com/watch?v=A_RUnE56Jjo)

The EMS charges battery devices from AC when the house exports more than it can
place, instead of letting that surplus leave.

**On by default**, for the installation and for every device. What keeps it from
acting is the surplus itself: it charges only against your own export, and stops
the moment the house needs the power back. It is still the one feature that can
spend energy rather than place it — read [user/safety.md](user/safety.md), and
note that a config upgrade turns it on for an installation that predates it.

## Configuration

The switch and the thresholds below are operating values: the first live start
moves them from `config.json` into `runtime-state.json`, where the Admin console
changes them and the EMS takes a change in its next cycle
([AC Charging Fields](technical/runtime-state.md#ac-charging-fields)). The limits
`max_total_charge_power_w`, `surplus_export_limit_w` and
`surplus_export_limit_seconds` stay in `config.json`.

```json
{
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
}
```

Per device:

```json
{
  "ac_discharge_enabled": true,
  "ac_charge_enabled": true,
  "max_charge_power_w": 0
}
```

`ac_discharge_enabled: false` forbids output only. The device takes no share of
the output and is never parked at the standby floor; a discharge that was
running is ended with a written zero; it may still be charged. It is the default
of a runtime switch, **AC discharging** on the device's card on the Control page
or `emsctl device WR1 ac-discharge on|off`, which takes effect on the next cycle
without a restart. Charging from surplus while the battery feeds nothing to the
house is the two switches together: **AC charging** on, **AC discharging** off.

See [technical/configuration.md](technical/configuration.md) for every key.

## What has to agree before a device charges

Six independent permissions, and any single no is enough:

1. `ac_charge_control.enabled`
2. the device's own `ac_charge_enabled`
3. a hardware model the catalogue records as AC chargeable — see
   [Which models charge](#which-models-charge)
4. current telemetry that allows charging
5. the device being online and enabled
6. nobody else owning its AC mode

## Which models charge

The permission is decided per model, not per protocol family: every ZenSDK model
builds the identical charge command, which proves the command is well formed and
says nothing about whether the hardware has an AC input for battery charging.

| Charges | Model | Rated charge power | Evidence |
|---|---|---:|---|
| yes | SolarFlow 800 Pro 2 | 1000 W | **measured** on real hardware 2026-09-13 |
| yes | SolarFlow 800 | 800 W | vendor manual: an on-grid input mode sets the AC charging power |
| yes | SolarFlow 800 Pro | 1000 W | vendor manual |
| yes | SolarFlow 800 Plus | 1000 W | vendor datasheet: 1000 W AC input |
| yes | SolarFlow 1600 AC+ | 1600 W | vendor: 1400 W for one unit, 1600 W with additional battery modules |
| yes | SolarFlow 2400 AC | 2400 W | vendor datasheet |
| yes | SolarFlow 2400 AC+ | 2400 W | vendor datasheet: the battery takes 2400 W of the 3200 W AC input |
| yes | SolarFlow 2400 Pro | 2400 W | vendor manual: the battery takes 2400 W of the 3200 W AC input |
| yes | SolarFlow 3000 Mix AC+ | 3000 W | vendor datasheet: 800 W by default, 3000 W in Premium mode |
| yes | SolarFlow 4000 Mix AC+ | 4000 W | vendor: 4000 W hard-wired; on a Schuko plug the device holds 3000 W |
| yes | Hyper 2000 | 1200 W | vendor manual: AC rated power |
| no | AIO 2400 | — | different system architecture |
| no | Hub 1200, Hub 2000 | — | only via an ACE 1500, which the EMS cannot command |
| no | ACE 1500, SuperBase | — | telemetry-only: no write path at all |

The limit comes from the device's own `chargeMaxLimit` (or `chargeLimit`, the
name some firmware uses), capped by its model's **rated charge power** in the
table above, by `max_charge_power_w` and by the system maximum. The rating is
the figure Zendure itself states for the model in a datasheet, manual or
support article. A device that reports no ceiling uses that rating. A device
that *reports* a ceiling of 0 has refused a charge, and neither the rating nor
`max_charge_power_w` overrides that. A device with no usable ceiling charges
nothing and logs `ac_charge_ceiling_unknown`.

**On MQTT a charge is also held to the device's `max_power`.** The MQTT client
refuses any command above `max_power` before it publishes, a charge as much as
a discharge, so the regulator never allocates more than that to an MQTT device.
A 2400 AC on MQTT with the default `max_power` of 800 W therefore charges at up
to 800 W; raise `max_power` for the device to let it take more.

Only the 800 Pro 2 was put on a probe here. The rest are enabled on the strength
of the vendor catalogue, which is recorded per model as `charge_evidence` and
surfaced in the `ac_charge_not_delivered` warning below. If a row turns out to
be wrong, the failure is quiet but not silent: the command is accepted, no
current flows, and that warning fires.

### Checking a model that is enabled from the catalogue

If your model's evidence is **vendor catalogue** rather than *measured*, nobody
has yet seen it draw a commanded charge. Four things settle it, and all of them
are read-only:

1. **Does the EMS ever decide to charge?** `event=ac_charge_direction` with
   `charging=true` in the log. If it never appears, the installation is not
   exporting enough for long enough — check `charge_start_w` against your actual
   surplus before concluding anything about the hardware.
2. **Does current actually flow?** The device tile's **AC Charge**. A number
   above zero while the EMS commands a charge is the proof.
3. **Does the EMS complain?** `event=ac_charge_not_delivered` is the negative
   result: the command was accepted and nothing flowed for six cycles. If it
   fires repeatedly, the catalogue row is wrong for that model — switch AC
   charging off for the device (dashboard, or `emsctl.py device NAME ac-charge
   off`) and please report it.
4. **What does the device say about itself?**

   ```bash
   python3 emsctl.py diagnose --hardware --json
   ```

   Each device carries `reported_properties` with the property **names** it
   reports (never values) and which of them the EMS does not read. That is the
   most useful thing to send back from an unfamiliar model: it says whether the
   device reports `chargeMaxLimit` at all — without it the EMS falls back to the
   model's rated charge power — and it is how fields the EMS was never taught
   get found.

Note that `max_total_charge_power_w` defaults to **0**, no installation limit:
each device charges up to its own ceiling. A charge is drawn through the fuse
that protects the circuit, unlike feed-in, which adds to the current on it. Set
a limit where several devices on one circuit should not charge at their full
power together. Until 2026-11-13 a 0 here meant no charging from surplus at
all; to keep it off, switch `ac_charge_control.enabled` off instead. A config
that still holds the former default 1200 is cleared to null, which means no
limit too, at its next start (see
[Old Defaults](technical/configuration.md#old-defaults)); enter the limit again
afterwards to keep one.

## Behavior

A small charge is **concentrated rather than spread**. Devices are weighted by
the room left in their batteries, so a nearly full one takes a sliver — and a
sliver still costs a full AC direction change while buying nothing, and may be
too small to show up in `gridInputPower` at all. Shares below
**`min_device_charge_w`** (50 W by default) are therefore dropped and
re-allocated to devices that can use them, down to a single device if need be.
Six devices taking 21 W each is six direction changes buying nothing; one device
taking 126 W is one that works. A device that is already charging keeps its
place until its share falls below **`hold_charge_w`** (25 W by default, never
above `min_device_charge_w`), so a total wobbling around the point where a share
crosses the minimum does not switch its AC direction out and back in. A
SolarFlow 800 Pro 2 delivered a 25 W charge, 5 W of a 10 W one and nothing of
5 W.

Charging starts only after the discharge side has already reached zero and a
surplus above `charge_start_w` has persisted — `entry_confirm_cycles` of the
last `entry_window_cycles` observations, five of seven by default. The surplus
is what remains once the chargeable devices stop feeding out: a device held at
the standby floor `min_output_limit` exports those watts itself, and they vanish
the moment it switches to charging, so they are not counted. An observation is
a new meter reading: with a meter slower than the loop, the cycles that only
repeat its last reading do not count, so five observations take five readings
(see [One correction per reading](technical/control-logic.md#one-correction-per-reading)),
and neither does a reading a set write dead time holds
([Dead time after a write](technical/control-logic.md#dead-time-after-a-write)).

Charging ends once **`exit_confirm_cycles`** of the readings since it began
showed no surplus left -- two by default, counted within the same
`entry_window_cycles` window -- so a short load spike such as a fridge
compressor starting no longer ends the charge and moves the relay twice. Until
then the device stays in charge mode: the charge winds down, but every device
charging keeps at least `hold_charge_w` (25 W), since 0 W would switch it to
output. From 25 W a device returns to a 300 W charge in about 4 s; held in
charge mode at 0 W it took about 13 s. Only readings
the regulator uses count; a repeated reading, or one held after a write or a
direction change, holds the charge without counting. The way back stays
bounded: an import of at least **`exit_import_w`** (1000 W by default, 0 off)
ends a charge at once, and so does switching the feature or the device off, a
stale meter or no device left to charge. `exit_confirm_cycles` 1 ends a charge
on the first reading without surplus.

The first discharge after a charge is what the house draws. Until the device
has switched — on an 800 Pro 2 about three seconds for the direction and five
for the discharge — the meter still shows the AC input it draws, and that
import is not the house's. So while a device leaves the EMS's charge, or takes
the one exit after a start, its AC input is left out and the discharge is sized
from the house, then regulated from there. Before, a 243 W charge left into a
100 W house was followed by about 180 W of export for ten seconds. See
[technical/control-logic.md](technical/control-logic.md#leaving-a-charge).

The lower edge of the band is derived, never configured:

```text
stop = max(0, charge_start_w - charge_hysteresis_w)
```

A load oscillating around zero causes no mode change at all: idle and discharge
are the same AC mode, and the mode boundary sits at `charge_start_w`.

See [technical/control-logic.md](technical/control-logic.md) for the direction
rules and why entry and exit measure different quantities.

## Runtime control

Both switches take effect without restarting the EMS, from the CLI:

```bash
python3 emsctl.py ac-charge disable            # the whole feature
python3 emsctl.py device WR1 ac-charge off     # one device
```

or from the **Runtime settings** on the dashboard's **Control** page, signed in
([write mode](dashboard.md#dashboard-write-mode)) — the **AC charging** card for
the installation, and the **AC charging** switch on each device's card; see
[Runtime settings](user/dashboard/runtime-settings.md#3--the-cards).

Switching the EMS off (`system.enabled`) or a single device (its runtime
`enabled`) is not one of these switches, but it also ends a charge: a device the
EMS is charging gets one final command — the exit to idle — and then nothing
more, logged as `ac_charge_ended_on_disable`. Without it a disabled device kept
drawing from the grid with nobody watching. The command has done its job when
the device reports that it left the charge, not when it answered: a device that
took it and charged on is sent it again once the resend window has passed (30 s,
the MQTT confirmation window), and nothing in between. A device whose report
carries neither `acMode` nor a charging `acStatus` shows its charge only by its
grid draw, and one that draws a few watts while idle never shows it left: after
three exits that only such draw followed, the EMS leaves the charge to the
device once the last resend window has passed, said once as
`ac_charge_left_to_device`, and sends it no further exit.

A claim that takes a charging device from the regulator — an operator park
(`runtime_role` `ac_input`) or a maintenance routine such as the full-charge
assist — is held to the same rule, logged with `reason=claimed` and the claim's
own reason as `claim`. The exception is a claim that commands a charge of its
own and can write it: an AC-input role on the local API, whose power is
`ac_charge_power_w` or, without one, the device's charge ceiling, with state
reconciliation allowed and control switched on, takes the charge over.
The EMS releases its record of it (`ac_charge_handed_to_claim`) and writes
nothing, and stopping the EMS does not end the claim's charge. Switching control
off does not end an operator's park either; the full-charge assist's charge,
which the EMS started, is ended like the regulator's (owner decision
2026-10-10). A claim set while control is off cannot write, so the EMS's charge
is ended, and the claim's power goes out once control is on again. A park as AC
input at 0 W ends the EMS's charge by its setpoint alone on the local API —
`inputLimit = 0`, the device staying in `acMode = 1` for the role, so the relay
is not moved out and back; over MQTT, where nothing keeps that role, it is the
exit to idle.

Both switches are operating values and live in
[runtime-state](technical/runtime-state.md) only. A value in `config.json` seeds
it only where the runtime state holds none yet; otherwise the next live start
keeps the running value, removes the file's and warns that it was not taken. The Dashboard and the Admin's
**Settings & devices** show and change the same value, the one the EMS applies.

## Safety

A power command — charge, idle or discharge — travels on the device's normal
transport write gate. Charging is not gated separately: what prevents it is the
permission set above, not a second gate. Making the way *back* depend on an
extra gate would leave hardware drawing from the grid when that gate closed.

A stop by SIGTERM or SIGHUP (`docker stop`, `docker compose down`,
`systemctl stop`) leaves a running charge alone: an update or a restart is
meant to preserve the last state, not reset it. The EMS does return a charging
device on Ctrl-C and when it stops by *itself* — `--once`, `--max-cycles`,
`--duration`, an unhandled error — because nothing is coming back to supervise
it. In normal
operation a failing control cycle is not such a stop: the EMS keeps running.
From the third failed cycle in a row it returns a charging device best effort
with the same release, logged as `ac_charge_released_after_failed_cycles`;
the process goes on, so that release keeps the resend window and goes out
again while the charge is on record, and a cycle that runs through lets the
regulator charge again after its entry confirmation. The charge is bounded by
the device's own maximum SoC either way. See [user/safety.md](user/safety.md).

An export the EMS allowed a device that cannot store its PV (`gridReverse = 1`, see
[control-logic.md](technical/control-logic.md#a-full-device-passes-its-pv-to-the-charge))
is refused again on every clean stop, a requested restart included, and when
control or the device is switched off or cycles keep failing: unlike a charge,
it would never end by itself.

**While the regulator charges a device, it owns that device's AC direction.**
Every cycle each device gets a default claim of `ac_output`, and the state
reconciler writes `acMode` whenever telemetry disagrees with the claim — so
without a claim of its own the regulator's `acMode = 1` would be overwritten
with `acMode = 2` once per loop, against the power command putting it back. The
regulator therefore claims the device at priority 100 with *no* desired mode,
meaning "the power command owns this". An operator park (150) or maintenance
(200) still takes the device away mid-charge — and ends the EMS's charge with
one command, see above — and a device found in AC input after a start gets the
one exit described next.

**After a start, AC input gets one exit; after that it is whoever holds it.**
A stop by SIGTERM or SIGHUP leaves the EMS's charge running on purpose, and the
next process has no record of it: telemetry cannot tell that charge from an
app's or, at the battery floor, from the firmware's protection charge. So once per
process start, a device the EMS could have charged that it finds in AC input —
above the floor as at it, charging or not — gets the exit, on the power
command's own gate; `allow_state_reconciliation_writes` does not have to allow
it. The exit counts once the device reports that it took it: out of the charge,
or charging at a setpoint it did not show when the exit went out. A device that
answers it and stays in AC input gets it again once per resend window, three
times in all; a firmware that puts its protection charge straight back at the
same setpoint looks exactly like that, so after the third the AC input is its
holder's all the same, said once as `ac_charge_start_exit_unconfirmed`. A
disabled device, and every device while control is switched off,
gets it as its final command, logged as `ac_charge_ended_on_disable` with
`charge=unproven_charge`: the state reconciler stands down for the device
until that exit is taken, so waiting for the device to be enabled again left
it with neither. A device in AC input again after it took that exit, or still
after the third, is someone else's. At the floor that is the firmware charging
an empty pack by itself, and nothing is written until
that charge ends. Above it, an app or a schedule holds the device, and it gets
what it got before charging existed: the bare `outputLimit` on the local API,
which it ignores in AC input, with the state reconciler taking it back only
where its gate allows; over MQTT the next power command, which carries the
direction. The exit is only for a device the EMS could have charged: with the
feature or the device's **AC charging** switch off, or on a model without an AC
charge path, no charge can be the EMS's own, so a floor charge is the
firmware's from the first cycle and nothing above the floor changes. Nor is it
for AC input held under an operator's AC-input role or a maintenance routine:
that is the claim's, and releasing the role later sends no exit, whether or
not the EMS restarted while the role held. The EMS's
own record survives a reset of its regulation memory and a device's absence,
because the transport keeps it: it opens with a charge command and ends only
when the device reports that it left the charge. A device
still charging after an exit it answered and did not carry out is therefore
still the EMS's own, and is sent the exit again, never handed to the firmware.
For the same reason a failed read or a device that is unreachable for a while
does not make a floor charge unattributable: whatever charges there when it
answers again is the firmware's, and no exit is written into it. A
firmware charge counts from the moment the device shows the charge mode with a
setpoint, before current flows, so the state reconciler leaves its first two
seconds alone too. The night idle, which writes only the devices it parks, still
sends a device forbidden to discharge the exit it is owed — the one after a
start, and the resend to the EMS's own charge — logged as
`night_min_soc_idle_charge_exit_write`. See
[technical/control-logic.md](technical/control-logic.md#firmware-owned-charging).

**Leaving a charge is one command, on every transport.** A device in
`acMode = 1` ignores a bare `outputLimit`, so the way back carries the direction
with its setpoint: `smartMode=1`, `acMode=2`, the new `outputLimit` and
`inputLimit=0` in one write. MQTT always sends that set. The local API keeps its
single-property `outputLimit` write, and sends the set while a charge the EMS
commanded is on record, until the device reports that it left the charge, and
for the one exit after a start. A device someone else holds in AC input — the
vendor app, a schedule — gets the bare `outputLimit` the EMS always wrote once
that exit is behind it; taking it back is the state reconciler's, behind its
own gate. An exit the device did not carry out, whether it accepted it or
answered with an error, goes out again once per resend window (30 s), and on
the local API nothing is written in between. Over MQTT the window holds back
the same target, but a changed one replaces an exit still on its way to the
device at once: every MQTT command carries the direction, so each is an exit
itself, and under a moving load a device that keeps charging gets one per
cycle, as it always did. The one exit after a start waits for the same
window once the device answered it, accepted or with an error, and on MQTT
while a command is still on its way. Only an exit the transport could not
deliver at all is due again at once, and it counts as none of the three
attempts. The exit therefore
needs no state reconciliation — with `allow_state_reconciliation_writes` off it
used to never arrive — and the shutdown release is a complete command rather
than an `outputLimit` the charging device ignored. That release is the last
command the process writes, so it is sent whatever the resend window says, and
`ac_charge_released_on_shutdown` is logged only when the transport took it —
`ac_charge_release_failed` when it did not, and `ac_charge_release_withheld`
when the write gate kept it back (dry run, simulation). A dry run never puts a
charge on a device, so its release is for the regulator's target only; each
release event names the record it acted on, `charge=ems_charge_on_record`,
`charge=regulator_target`, or `charge=battery_full_charge_assist` for the
full-charge assist's charge, which the controller keeps on a record of its own
(see [battery-full-charge-assist.md](battery-full-charge-assist.md)). On an MQTT device whose commands are
acknowledged (Hyper 2000), a change of direction does not queue behind the
command it replaces.

**Inside a running charge the local API changes the power with one value.**
Entering a charge is the atomic set. Once the device shows the charge mode the
EMS set — `acMode = 1` with `smartMode = 1`, after a charge this EMS started — a
new charge power is a bare `inputLimit`, which the device honours inside the
charge direction (measured on an 800 Pro 2, 2026-09-13). `smartMode` is a
flash-persistent mode, and the full set on every power change rewrote it several
hundred times an hour under a noisy surplus. Whenever the device shows anything
else, the set is sent whole again. MQTT keeps sending the set.

**A running charge is stopped even when the new target is zero.** The write
deadband suppresses a command that would change nothing, and it decides that by
comparing the target against what the device is doing. A charging device reports
`outputLimit` 0 and `outputHomePower` 0 while drawing hundreds of watts, so the
reference is taken from the measured AC input instead — otherwise "switch this
device off" would compare 0 against 0, skip the write, and leave the hardware
charging. A device that already shows the exit written (`acMode = 2`, no
`inputLimit`) while its current runs down for about two seconds is not sent the
exit again. Local-API devices are also covered by the state reconciler's
`acMode` reconcile; MQTT control devices have no state reconciliation and so no
such path.

**A charge does not outlive the meter that justifies it.** A grid-meter client
that cannot reach its hardware returns the last good reading and marks it stale;
nothing caps how long it may do that. For discharging that is tolerable — the
EMS keeps placing energy you already own. Charging spends, and a held reading of
"still exporting 900 W" looks exactly like a real surplus, so charging stops
once the last successful read is older than `telemetry_max_age_seconds`
(default 10 s, about two loops) and logs `ac_charge_stopped_stale_meter`. A
single missed read is tolerated on purpose: ending a charge for one dropped
packet costs a full re-entry window.

That tolerance keeps a charge running; it never starts or sizes one. A held
reading is not an entry observation, however young, and the cycle that leaves
night/minSoc idle — which starts without a commanded total — holds what the
devices are doing rather than integrating the held reading into a first charge.
That hold is not part of the feature: it applies with AC charging off too, to
every cycle that starts without a commanded total, see
[technical/control-logic.md](technical/control-logic.md#grid-meter-unavailable-hold).

## Known interactions in a mixed fleet

**A device that cannot charge still honours the standby output floor.** While
one device charges, another that may not will be written `min_output_limit`
(10 W by default) rather than zero, because that floor exists so a device is not
told to stop. It reads as a contradiction during a charge and costs a small,
continuous round trip. It is the floor's normal behaviour whenever the EMS wants
zero from a device, not something charging introduced; set `min_output_limit` to
0 if your hardware tolerates a true stop.

**A device that drops off the network mid-charge keeps charging.** The EMS
cannot write to a device it cannot reach, so the last commanded charge stands
until the device returns — at which point the EMS commands it back. The total
target adapts immediately: the unreachable device leaves the charge capacity and
the remaining devices take over what they can.

**A pack being drained is not charged.** If something outside the EMS draws from
a battery — a third-party inverter on the same pack — that device is skipped for
charging rather than charged through it. A device feeding out under its
`outputLimit` is not drained from outside as long as the pack delivers no more
than that output plus a 60 W margin for the inverter's own consumption (a
judgement, not a measurement): the EMS is the
only writer of that value, so the standby floor `min_output_limit` does not
keep a device out of charging, while an off-grid load of several hundred watts
on the same pack still does. Running an EMS alongside another
controller on the same hardware remains unsupported; see
[user/safety.md](user/safety.md).

**Night/minSoc idle does not swallow a surplus.** A device with no PV input and
an empty pack looks exactly like a plant at night. While the idle holds, the
charge decision keeps running on the meter's export against `charge_start_w`,
and once it enters a charge — the same five of seven observations as always —
the idle is left with `night_min_soc_idle_exit reason=ac_charge_surplus`. A single export spike does not end the idle, and a stale meter
reading never does. See
[technical/control-logic.md](technical/control-logic.md#night--minsoc-idle).

**A device with no battery never charges**, whatever its configuration says.
Battery presence is read from telemetry, not from the config.

**A device that stops answering hands its share to the others.** Its capacity
leaves the total, its target collapses to zero, and the remaining devices take
up the slack; the direction holds while something can still absorb the surplus.
The EMS cannot write to it, so it keeps whatever it was last told — the same
situation as a killed process, except the EMS is running and will command it
again the moment it answers. See [user/safety.md](user/safety.md).

**The full-charge assist outranks the regulator.** Both want the AC direction of
the same device, and the claim ladder settles it in one place: the assist (200)
beats the regulator (100), its claim forbids output control, and the regulator
stops commanding that device in the same cycle rather than both writing a
direction at it. Before `force_time` on the day it started the assist claims
nothing: it takes the battery's charge from the device's own PV, and a surplus
charge of the regulator's may still go to the device (see
[The day's PV first](battery-full-charge-assist.md#the-days-pv-first)).

### Known limit: a device that accepts a charge and draws nothing

A model whose catalogue row is wrong still **holds its share of the
allocation**. Measured on a two-device fleet where only one responds: both are
commanded 600 W, the EMS assumes 2000 W of capacity, 600 W is absorbed, and the
rest of the surplus keeps leaving. The working device does not take up the
slack.

`ac_charge_not_delivered` names the device, so this is diagnosable rather than
silent — but until you act on it the fleet charges at part of its capacity. Turn
AC charging off for that device on the dashboard (or `emsctl.py device NAME
ac-charge off`) and please report it, so the catalogue row can be corrected.

It is not dropped from the allocation automatically on purpose. Doing that needs
a signal that a device is not charging, and both available witnesses can be
absent on a model nobody has measured: `gridInputPower` may not be reported, and
`acStatus` is not in every MQTT snapshot. Excluding a device on a missing field
would stop a charge that works. The first measurement on an unproven model is
what decides this, which is why `diagnose --hardware` reports the property names
a device actually sends.

## Where charging is visible

A charging device reports `output` as 0, so anything that reads the output
alone shows it as idle. The measured AC input power (`gridInputPower`) is
carried alongside the output and surfaces in these places:

| Surface | Name |
|---|---|
| Dashboard device tile | `ac_charge_w` |
| Dashboard flow / snapshot total | `inverter_charge_w` |
| Analytics | the **AC Charge** series and overlay |
| `emsctl diagnose --control` | the configured band, limit, permitted devices and those the configured model refuses |
| InfluxDB | `zendure_device.grid_input` |

This is the measured value, not the commanded charge target. The two differ by
the device's own ramp, which was measured at 100–170 W/s.

The dashboard's energy flow — on the Overview, drawn as **System** or **Per
device** — has no grid → inverter pipe in either mode. **System** joins the
inverters at the home as the per-device view does: the inverter → home line
carries the fleet's output minus its charge and turns round and takes the grid
colour when the charge is the larger. The difference shows once it reaches 5 %
of the larger side and rests again below 2.5 %, so a fleet charging about as
much as it feeds does not flicker; the grid → home line carries the whole meter
reading. The inverter states `AC charging <W>` beneath its output. Per device,
a charging inverter's line turns round and takes the grid colour, and its node
shows the charge as a negative figure. See
[Overview and navigation](user/dashboard/overview.md#3--energy-flow).

Preview it with `serve_dashboard_preview.py --scenario ac-charging`.

Energy statistics count charged energy separately (**AC charging**, kWh) and
deliberately attach no monetary value to it. The Energy page lists it in
**Expert**.

The household load is corrected for it: the grid meter cannot tell a charging
device from an appliance, so the charge power is subtracted again before
`home_load_w` is reported. Without that, a device charging at 800 W would show
up as 800 W of extra household consumption.

## Logs

```text
ac_charge_band_collapsed
ac_charge_capacity_below_stop
ac_charge_ceiling_unknown
ac_charge_direction
ac_charge_end_failed
ac_charge_end_withheld
ac_charge_ended_on_disable
ac_charge_entry_rate_limited
ac_charge_handed_to_claim
ac_charge_left_to_device
ac_charge_not_delivered
ac_charge_refused
ac_charge_stopped_stale_meter
ac_charge_kept_across_stop
ac_charge_released_after_failed_cycles
ac_charge_released_on_shutdown
ac_charge_release_failed
ac_charge_release_withheld
ac_charge_start_exit_unconfirmed
```

`ac_charge_start_exit_unconfirmed` is a `warning`, said once per device and
start: the one exit to AC input found after a start went out three times and
the device stayed in AC input. `left_to=firmware` is a charge at the battery
floor, left to the firmware's protection charge; `left_to=holder` is AC input
above it, which gets what it got before charging existed.

`ac_charge_left_to_device` is a `warning`, said once per charge: the device's
report carries no known `acMode` and no charging `acStatus`, so after the EMS's
exit only its grid draw (`grid_input_w`) showed the charge, after `exits=3`
exits and the last one's resend window. It may be a few watts the device draws
while idle; if the field shows a charge, end it in the Zendure app or with
`emsctl.py device WR1 ac-mode output`. For the full-charge assist's charge it
carries `charge=battery_full_charge_assist` (see
[battery-full-charge-assist.md](battery-full-charge-assist.md)).

`ac_charge_direction` is `info` when the direction changes and `debug`
otherwise. `ac_charge_entry_rate_limited` is a `warning`: reaching the hourly
cap means the thresholds do not fit the installation.

`ac_charge_entry_rate_limited` is said **once per episode**, not once per
cycle: the condition holds as long as the surplus does, and one line per loop
buries every other event instead of surfacing this one. The usual cause is a
collapsed band — `charge_hysteresis_w` at 0, or `charge_start_w` at 0 — which
puts entry and exit at the same threshold; `ac_charge_band_collapsed` names that
once at startup and once at each change of the thresholds.

`ac_charge_kept_across_stop` is an `info` and the counterpart of
`ac_charge_released_on_shutdown`: a stop by SIGTERM or SIGHUP leaves a charging
device as it is, because a restart is coming. It names the signal that ended the run
and every device the EMS last put into charge — by the same record the release
uses, so a charge whose regulator target was reset or zeroed is named too — so
a device still drawing after `docker compose down` is explained rather than
surprising. The release event is what you see when the EMS stopped by itself
or by Ctrl-C.
`ac_charge_released_after_failed_cycles` is the same release after failed
cycles in a row, with `failed_cycles` and the same `charge` field; a release
that could not be written or was withheld then carries `failed_cycles` too.

`ac_charge_capacity_below_stop` is a `warning`, said once until the capacity is
sufficient again: the
devices that may charge can together take no more than the band's lower edge
(`stop = max(0, charge_start_w - charge_hysteresis_w)`), counting
`max_total_charge_power_w`. A charge that small would leave again on the next
cycle, so the EMS does not start one. Raise `max_total_charge_power_w`,
`max_power` on an MQTT device, or `max_charge_power_w` where it is set below
the device's ceiling, or lower the band.

`ac_charge_ceiling_unknown` is a `warning`, said once per device until it has
a usable ceiling again: the device
may charge by every other rule, but has no usable ceiling. With
`reason=no_reported_or_rated_charge_limit` it reports no `chargeMaxLimit` or
`chargeLimit` and its model carries no rated charge power; set
`max_charge_power_w` for the device to unblock it. With
`reason=device_reports_zero_charge_limit` the device itself reports 0, which
the EMS respects even over `max_charge_power_w`; check the charge limit in the
Zendure app. While another device charges, the dashboard's **Control** page
says so for such a device under **Decision per device**
(`ac_charge_no_ceiling`): *… may charge, but has no charge limit to charge
at …*.

`ac_charge_refused` is a `warning`, said once per device and reason, and again
only if the reason clears and returns. The device may charge by the operator's
switches and answers, but leaves out something a charge cannot do without, so
it is never charged: `reason=pack_count_unreported` — the report carries no
`packNum`, even beside a populated `packData`; `reason=max_soc_unreported` — no
`socSet`; `reason=model_unidentified` — neither a pinned `hardware_profile` nor
the reported `product` names a known model, and the line carries both as
`pinned_profile` and `reported_product`. None of these is the device refusing:
a confirmed zero packs, a reported zero charge limit and a full pack are, and
say nothing. A pinned model wins over a reported product that names another
one, so that is not a refusal either. `diagnose --control` lists what config
alone can tell — a pinned model without an AC charge path
(`model_cannot_charge`), an MQTT device whose pin names no known model
(`model_unidentified`), a telemetry-only device (`telemetry_only`) — under
**Refused devices**.

`ac_charge_stopped_stale_meter` is a `warning`: the load reading the charge
rests on stopped being a measurement. It means the grid meter is unreachable,
not that anything about the charging is wrong.

`ac_charge_not_delivered` is a `warning` and the one to watch on a model
enabled from the catalogue rather than from a measurement. It fires once when a
commanded charge has produced no measured AC input for six consecutive cycles,
and carries the model and its `charge_evidence`. It **changes nothing** — the
charge keeps being commanded. If it repeats on your hardware, that model's
catalogue row is likely wrong; turn AC charging off for the device on the
dashboard (or `emsctl.py device NAME ac-charge off`) and please report it.

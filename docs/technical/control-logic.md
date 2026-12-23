# Control Logic

> **Video:** [Energy Control Loop](https://www.youtube.com/watch?v=pkzMWn6v6Vw)

The EMS calculates power targets from local load and device telemetry.

For a visual user-facing map of where each `config.json` parameter affects the
control chain, see [control-flow.md](control-flow.md).

## Pipeline

1. Reload `runtime-state.json` if changed, then apply the
   [schedule](../scheduler.md)'s due switch points as runtime values.
2. Read the grid meter, note whether it delivered a reading no earlier cycle
   used ([One correction per reading](#one-correction-per-reading)), and
   correct it for the targets sent after it arrived
   ([Dead time after a write](#dead-time-after-a-write)).
3. Read Zendure telemetry.
4. Detect runtime capabilities.
5. Run state reconciliation when due.
6. Detect strict night/minSoc idle.
7. Stabilize total target, measured from the
   [grid target](#grid-target).
8. Decide the charge direction, on the surplus before the grid target.
9. Allocate target across devices, each at most its
   [battery care](#battery-care) ceiling.
10. Apply device limits, and the device ramp when it is switched on.
11. Apply `min_output_limit` while enabled (output direction only, never above
    a device's battery care ceiling).
12. Apply deadband and write gates.
13. Write the power command only behind safety gates.

## Reading Device Reports

Both transports read a device's report through one filter
(`observable_metrics` in `ems/zendure_mqtt/snapshot.py`): a field that is not a
finite number below 2^53 is read as missing. Past 2^53 a float no longer holds
every integer, and the full-charge state store keeps several of these fields as
SQLite integers, which end at 2^63; a local API report with a `socLimit` of
1e19 or an `acStatus` of 2^63 used to fail every control cycle there, before
any device was written. The local API names each dropped field once in the log
(`http_report_value_ignored`); for MQTT see
[zendure-mqtt-power-control.md](zendure-mqtt-power-control.md).

A missing field reads as 0, which for most fields is the reading itself. Every
field a state reconciler writes is read as unknown instead, because a write
follows from it (owner decision 2026-10-12: the EMS does not write blindly over
a state it does not know): `acMode` (see
[who owns a device's AC direction](#who-owns-a-devices-ac-direction)), `minSoc`,
which no reconcile writes while the report carries none
([winter-mode.md](../winter-mode.md#state-after-a-restart)), and `socSet`,
`smartMode`, `gridOffMode` and `inputLimit` (K20). Over a missing `socSet`,
`smartMode` or `gridOffMode` nothing is written; over a missing `inputLimit` only
the charge power of an `ac_input` role the operator set, entered or the device
maximum, as for `acMode`. The full-charge assist's `acMode=1` and its charge power go out together or not at
all, and its restore over a missing field never holds the device out of output
control for good (see [safety-model.md](safety-model.md#socset-and-inputlimit)). Each
such field is logged once per device as `unknown_state_field` (with `field=`;
a `minSoc` winter mode plans as `winter_min_soc_unknown`) until the report
carries it again. A report without a known `acMode` shows no direction either:
the record of a charge, a transport's or the assist's, counts such a device out
of the charge only while it draws nothing from the grid. A device that draws a
few watts idle never shows that, so a transport's record leaves the charge to
the device after three exits that only grid draw followed, once the last
resend window has passed (`ac_charge_left_to_device`); the assist's record
does the same for the exits of a switch-off, a release after failed cycles or
its restore, beside its own cap of three exits, and with control on its
running charge is sent no exit over such a report
(see [battery-full-charge-assist.md](../battery-full-charge-assist.md#over-a-report-without-a-field-it-writes)).
Before, a report without `smartMode` got
`smartMode=1` every reconcile interval, and one without `gridOffMode` got the
runtime offgrid mode every cycle, with nothing in the next report to say it took.

The device settings (light, fan, buzzer, battery heating) are reconciled every
cycle by their own reconciler, beside the offgrid mode, and only where the
operator set one: a missing property is unknown there too and is not written
over (see [Device settings](runtime-state.md#device-settings)).

`minSoc` has one writer, the periodic SoC reconcile, also while a full-charge
assist runs (the assist writes `socSet` alone). It writes winter mode's target,
or where winter mode plans nothing the configured `min_soc`, and holds every
raise to one rule (`cfg.winter_min_soc_raise_limit`): written once it leads the
SoC by at most three points and does not land on it, a lowering at once. Only
the `noon_step` policy's own daily step may lead further. See
[winter-mode.md](../winter-mode.md#why-three-points) for the field evidence. A
SoC write carries only the bounds that differ from the report: an unchanged
`minSoc` is not sent again with a `socSet` change (K21), also not while it
equals the SoC, where a `minSoc` write makes an 800 Pro 2 draw about 1.2 kW from
the grid for a few seconds.

## Stable Fast Output Control

The controller keeps an internal `commanded_total_w`. It is signed: positive is
power supplied to the house, negative is power drawn from AC into the batteries.
Its lower bound is zero unless the system is in charge direction, which is what
keeps the integrator from winding down into a charge nobody decided to take.

It calculates:

```text
desired_total_w = commanded_total_w + filtered_load_w
```

Positive load is integrated only when at least one active online device has
export capacity. Export capacity means current PV on `solarInputPower` or
`solarPower1` through `solarPower4`, confirmed discharge capability, or current
home output. Without export capacity, the controller holds `commanded_total_w`
at the standby total derived from `min_output_limit` and the number of active
online devices.

Then it applies:

- load deadband
- no-export-capacity hold
- target deadband
- median/EMA filtering, while `filter_enabled` is on with the `median_ema`
  method and `median_window` is above 1 or `ema_alpha` below 1 (by default the
  filter is off)
- optional sign-change fast response for large import/export direction flips
- total ramp limit: a rising total by `ramp_up_w_per_cycle`, a growing charge by
  `ramp_down_w_per_cycle` counted from zero; a falling output follows the reading
  at once, down to zero
- per-device ramp limit, when `device_ramp_enabled` switches it on (off by
  default)
- stale telemetry ramp reduction
- large import/export ramp bypass multiplier

This makes short loop intervals usable without large alternating target swings.

The one exception is a device leaving an AC charge: for those cycles the total
is sized from what the house draws instead of integrated, see
[Leaving a charge](#leaving-a-charge).

The sign-change fast response only adjusts the filtered load value inside the
median/EMA stage. It does not bypass total ramping, per-device ramping, write
deadbands, write gates, or state reconciliation safeguards.

### Grid target

Two grid targets set the meter reading the regulation settles on, each signed
in watts, import positive and export negative, from -200 to 200 W:
`system.grid_target_discharge_w` while the battery discharges and
`system.grid_target_charge_w` while a surplus charge runs. Both default to 0,
where the EMS aims for 0 W at the meter, as it always has. A cycle reads the
charge target when a charge is running as it starts, otherwise the discharge
target. The load filter reads the meter itself; the target is subtracted from
the filtered reading, so both deadbands, the large import/export bypass, the
ramps and the totals all measure from the target and the load deadband is
centred on it. A target changed at runtime counts from the next new meter
reading, and the filter's history never carries a target. When the direction
changes, the other target takes over with the next cycle; the cycle that ends
a charge already sizes the discharge after it on the discharge target, unless
the meter is held, which sizes nothing.

- A discharge target of 10 W leaves a margin of import, so the battery does
  not feed the grid: 35 W of house load without PV settle at about 25 W from
  the battery and 10 W from the grid. One of -10 W feeds 10 W of battery power
  into the grid: the battery settles at about 45 W.
- A charge target of -10 W leaves a margin of export, so the battery does not
  charge from the grid: 80 W of surplus charge about 70 W. One of 10 W charges
  10 W from the grid on top: about 90 W.

No target starts a charge. Entry and exit ([Direction](#direction)) read the
surplus before the target is subtracted, exactly as at 0 W: a balanced meter is
no surplus however far below a target it sits, the export a discharge target
asks for is the battery's and no surplus either, and a charge ends when its
surplus is gone, not when the meter reaches the target. Entry also needs the
discharge total at zero, so with an export target while discharging, a charge
starts only once the surplus alone covers that export. A target cannot push the
discharge total below zero: the total's floor stays zero outside a charge.

A charge target asking for more export than the stop threshold would leave a
surplus between the two nothing to charge, and the battery would feed the
rest. So that export raises both thresholds: the stop threshold becomes the
export, and the start threshold at least the export plus the configured band,
the start threshold less the stop threshold (the hysteresis, unless that is
larger than the start threshold itself). With the defaults (start 150 W, hysteresis 115 W) a charge target of
-200 W starts a charge on 315 W of surplus, charging about 115 W, and ends it once
the surplus is 200 W or less; a charge target from -35 W upwards leaves the
thresholds as configured. The check that the chargeable devices can take more
than the stop threshold keeps the configured one.

The meter reading itself is unchanged wherever it is shown or recorded; the
dashboard's grid meter card and Control page, and `diagnose --control`, show
the target in effect beside it. Both are runtime values
(`emsctl system grid-target-discharge W`, `emsctl system grid-target-charge W`,
the Control page, a [schedule](../scheduler.md)), with the static values as
their defaults. `system.min_output_limit` still applies: a floor above the
house load less the target leaves the difference as export.

### One correction per reading

The loop keeps its fixed `loop_interval`, but the integrator adds each grid
reading once. A meter that keeps its last reading between two new ones — an
MQTT meter, the Tibber Pulse bridge's stream, a DSMR P1 telegram stream, a
HomeWizard P1 Meter or poweropti in front of a smart meter slower than the loop
— hands the same reading to several cycles. Adding it on each of them made the
same correction again and again: with a reading every third cycle, 600 W of
house load drove the output to about 1180 W, back to 10 W and up again. A
reading is what the client receives as one: an MQTT meter that republishes its
last value, or a broker that resends a retained one on reconnect, delivers it
as a new reading.

A cycle that sees a reading an earlier cycle already used:

- adds nothing to `commanded_total_w` and feeds nothing to the median/EMA filter;
- lets a correction the ramp or the ceiling held back carry on towards what
  that reading asked for, within each cycle's ceiling, as long as nothing else
  set the total in between (a device leaving a charge, control switched back
  on); otherwise the total holds. The floor is never carried: a charge, or a
  deeper one, starts only on a reading whose own cycle allowed it, so a charge
  entered on a reading starts with the next one, and a surplus gone by then is
  never charged from the grid;
- still applies the no-export-capacity hold, the floor and `max_total_power`;
- records no [charge entry observation](#direction), so the entry window counts
  readings, not cycles;
- judges a running charge on the total that reading asks for: the total from
  before its correction plus the reading itself, unfiltered. A reading that
  shows the house needs the power back ends the charge on the first cycle that
  repeats it, if its own cycle has not already, without counting the reading
  twice. Every permission — the feature, a device, a full battery, a stale
  meter — ends a charge on any cycle as before;
- sizes nothing while a device [leaves a charge](#leaving-a-charge), but notes a
  device that starts leaving, and the next new reading sizes on it.

Device ramps, battery care, night idle, state reconciliation and the write gates
run every cycle as before. Each client says which reading is which: a message,
a frame or a telegram, or a moved meter time stamp (or a new value under the
same one; a HomeWizard P1 Meter or poweropti that sends no time stamp counts
every read as new). A client that has
no way to tell its readings apart regulates every cycle as before: Shelly,
Modbus and E3/DC measure on every read, while EcoTracker, Tasmota and the
Zendure HTTP meters serve the last datagram of a reading head and, behind a
smart meter slower than the loop, can still hand one reading to several cycles.

A slower meter sees less: a change shows only with its next reading, and a
short load spike that one of its readings catches stands for the whole meter
period, so it can end a charge that a meter read every cycle would ride out.
Ending a charge is the safe direction, and entering again takes
`entry_confirm_cycles` new readings. A correction the ceiling held back follows
the reading that asked for it: when the ceiling rises before the next reading,
the output rises towards that demand even if the house has since dropped, and
a device can feed out more than the house needs until the next reading.

Unlike a [failed read](#grid-meter-unavailable-hold), a repeated reading logs no
warning and keeps the load filter. `diagnose --control` counts the cycles that
reused a reading (`meter_quality.repeated_readings`) and notes
`meter_slower_than_loop` when they are the majority.

### Dead time after a write

The integrator assumes that a reading shows the total already commanded. A
reading that reached the EMS before the last power write still shows the total
from before, and adding it counts that write's correction a second time. A
meter that pushes its readings — an MQTT meter, the Tibber Pulse bridge's
stream — delivers such a reading whenever one arrives between a cycle's read
and its write: the next cycle added it, and in the simulation a 500 W load step
then swung the output between nothing and the device maximum for good, with
the load filter smoothing (a window of 2, an EMA of 0.85).

Each new reading is therefore corrected by exactly what it cannot show: the
targets that went out to the devices after it arrived, and a target an MQTT
transport still holds in its queue (for a minute at most). A target counts when
an HTTP write returned or an MQTT target was published. A meter read at the
start of every cycle comes after every write before it and is corrected only
for an MQTT target that goes out while it is read. What a device had before
the first target the EMS sent it is not known, and that first change is not
corrected; a device whose control passes elsewhere — switched off, its control
off, in the AC input role, parked by the night idle — is forgotten, since what
it does meanwhile is no target of the EMS, and its next target counts as a
first one. An offline device keeps its last target.
The correction takes off only targets the reading cannot show, with two
exceptions: an HTTP write is dated when the request returns, so a frame that
came after the device took the target but before the answer is corrected for
it, and a device whose power something other than the EMS moved (a firmware
charge, the full-charge assist) is corrected against the last target the EMS
sent it. The corrected reading feeds the integrator, the load filter and the
bypass; logs, the dashboard and the control explanation keep the measured
value. A corrected reading sizes nothing while a device leaves a charge: the
device is still behind the target the correction assumes it had, and the
integrator takes over from there. A running charge judged on a cycle that
repeats a reading uses the reading as corrected when it came.

A reading is dated when it reached the EMS: an MQTT message or a Tibber frame
when it arrived, a polled reading by the read that first returned it. A DSMR P1
telegram stream over TCP is drained on each read, and a HomeWizard P1 Meter or
poweropti keeps the smart meter's last telegram until the next read, so behind
a smart meter that sends every 10 s a telegram that came between a cycle's read
and its write is dated after the write and not corrected. How long the meter
itself took before the EMS got the reading is not known either.

A device that follows its targets more slowly than the next reading comes
shows a write only after that reading, and no correction can tell how much of
it the reading already shows. In the simulation a device that delivered its
target 1.5 s late under a 1 s loop swung by several hundred watts for good,
with the load filter smoothing between nothing and its maximum.
`system.output_control.write_dead_time_seconds` (default `0`, off; up to 10 s)
covers that: a new reading that reaches the EMS before the last move of the
power plus that time is left alone like a
[repeated one](#one-correction-per-reading). It adds nothing to
`commanded_total_w`, feeds nothing to the filter and records no charge entry
observation; a correction the ramp held back carries on towards what the last
used reading asked for; and it sizes nothing while a device leaves a charge.
The power moves when the total of the targets the devices got changed by more
than `load_deadband_w` since the cycle before, dated by the last target that
changed what its device had, also when it goes out while the cycle reads its
meter. A target moved from one device to another, or one sent again unchanged,
moves nothing, and nothing does while a write gate is closed (dry run,
simulation, replay). State reconciliation writes (`acMode`, `inputLimit`) do
not either. At most three new readings in a row are left alone, so a total that
keeps moving cannot stop the regulation: the fourth is used whatever the dead
time says.

A dead time costs readings. Every reading it holds is one the regulator reacts
to a cycle later, so it pays off only for a device that is really slower than
the gap between a cycle's write and its next reading; for a device that
follows within that gap it makes the regulation slower and moves more energy
through the grid. Shorter than the device takes to follow it is no help either:
behind a pushed meter it holds every reading that came before a write and still
judges a charge on targets the device has not reached, and in the simulation a
charge on a steady 450 W surplus switched twelve times instead of once. Set it
to the time the device takes to follow a write, neither shorter nor longer; how
long a particular Zendure device takes has not been measured.

A running charge judged on a held reading is judged on the reading itself,
against the deepest charge the commandable devices were sent in the dead time
before the reading arrived: it shows no target that went out after it, and it
may still show any the devices had in that time. A standby floor fed out beside
a charge counts as house load there, as it does for the regulator. Judged
against the total from before the last used reading, a charge ramp still on its
way read as the surplus being gone, and a steady surplus entered and left a
charge twelve times in ten minutes; judged against the commanded total, which
runs ahead of the devices, a deficit right after an entry stayed hidden for
four readings. A deficit beyond that deepest charge ends the charge on the
reading that shows it; a smaller one ends it with the next reading the dead
time lets through.

`control-status.json` marks a held cycle (`grid_meter.reading_in_dead_time`).
`diagnose --control` counts them (`meter_quality.dead_time_readings`) and notes
`meter_readings_in_dead_time` when they are the majority. A correction is
logged at debug level as `grid_reading_corrected`.

### Dead time after a direction change

A device sent into or out of an AC charge changes its mode before any power
moves: a SolarFlow 800 Pro 2 drew a commanded charge within 4.5 s
(`ems/zendure/power_command.py`), about 2 s of it between the mode taking effect and
the current flowing. Older models may take longer. Behind a pushed meter the
next reading usually arrives in between. It still shows the surplus the charge is meant to absorb,
the integrator added it to the charge it had just commanded, and the device
then drew twice the surplus: import as large as the surplus itself, until the
reading after (#457). In the simulation a 230 W surplus drew 230 W from the
grid for five seconds, a 345 W one 255 W; the issue's screenshots show about
250 W and 240 W. Leaving a charge the same way, a
device that takes as long fed a 300 W load step 500 W of export.

`system.output_control.direction_change_dead_time_seconds` (default `10`, also
the most it takes; `0` off) holds those readings. A target on the other side of zero than
the one before switches a device into or out of a charge; a device that had no
target yet is taken to stand in the output direction. After a switch went
out, a new reading is held until the device reports the power of its new
direction — a measured AC input above zero into a charge, none out of it — and
a reading arrived after that report, which is the first one that can show it.
The time bounds the hold for a charge that never shows: a reading that
arrives later than the switch plus that time is used whatever the report says.
Leaving a charge is seen as soon as no AC input is measured, at once for a
device that reports none. Telemetry is fetched once a cycle, after the meter
is read, so behind a meter that has a new reading every cycle even a device
that follows within a cycle holds one reading: the regulator reacts a loop
interval later after every switch, also behind a polled meter. A meter slower
than the loop may bring no reading before the switch is seen, and then holds
none. A slower device holds one reading per cycle until it is seen,
up to the bound, so a long bound costs nothing where the device is quick.
No count of readings ends the hold, unlike the write dead time's three: a
switch is one event, and the next needs a new decision -- an entry its
confirming readings (`entry_confirm_cycles`, five by default), which a held
one is not -- so after an entry and the exit right after it the regulator
runs again within twice the bound.
A reading from before the switch went out is corrected for it as above, not
held. A held reading is handled like one in the
[write dead time](#dead-time-after-a-write): a running charge is judged on it
against the charge it was sent, and held on it without counting it towards the
[exit](#direction); an import of `exit_import_w` or more in
the reading itself still ends the charge at once, and with
`exit_confirm_cycles` 1 so does any deficit beyond the charge it was sent. When it does, a reading held only because a device sent into a
charge was not yet seen drawing it sizes the discharge from the house load as
the [way out of a charge](#leaving-a-charge) does, with that device's draw
taken as at least the deepest charge it was sent since the switch and its
output as none: its report trails its current by about two seconds, so the
reading may show more of the charge and less of a standby output than the
report, never more than was sent nor less than none. A charge counts as sent
once the write returned; one whose write timed out but reached the device
anyway is not counted. That device never makes the house larger than it is, and
the house is not left without power for the cycles the exit's own switch
holds. A reading the write dead time holds as well sizes nothing, as before,
and the exit then sends no power until a reading is used. The other devices
leaving a charge count with what they report, as on any reading. A switch is logged at info level when a
reading settles it, as `direction_change_settled` with the device, the
direction, whether the new direction's power was seen (`flow_seen`) and after
how long (`seen_after_s`), at the resolution of the loop: the first telemetry
fetch that showed it, not the moment the power started. A switch never seen
before the bound is one the device did not take or took later than the
bound. A switch replaced by the next one before a reading settled it, or one
of a device the EMS stopped commanding, is not logged.

A reading settles a switch when it arrived after the telemetry that showed the
new direction. A meter whose value is older than its arrival -- a Tibber
Pulse's telegram passes the bridge first -- by more than the time from that
fetch to the next reading the loop uses can still show the moment before the
power moved; behind the default five-second loop that is a lag of several
seconds for a meter that pushes every second or is polled, and less for one
that pushes more rarely or behind a shorter `loop_interval`: about the loop
interval less the push period.

## Calculated Values And Targets

`home` is a calculated runtime/dashboard value derived from currently available
telemetry. It is useful for visibility, but it is not the same thing as the
smoothed control target.

The control target can be filtered, smoothed, ramped, clamped, limited by
device state, and held back by write gates. The `outputLimit` written to a
Zendure device is the EMS command limit for that device; the actual Zendure
output can differ for a short time because of API delay, device behavior,
available PV/battery power, or firmware state.

Off-grid socket mode is an operator/device mode state. It is not output power
and should not be added to the home-load, target, or output calculation.

## Night / minSoc Idle

When all active and online devices are blocked at their discharge floor, the EMS
can enter a strict night/minSoc idle state. This state exists to avoid repeated
night-time API writes while still keeping the inverter wakeup value configured.

The state is entered only when every controlled device reports all of these
values exactly:

- `solarInputPower == 0`
- `solarPower1 == 0`
- `solarPower2 == 0`
- `solarPower3 == 0`
- `solarPower4 == 0`
- `packInputPower == 0`
- `outputPackPower == 0`
- `outputHomePower == 0`
- `electricLevel <= minSoc`, or `socLimit == 2`, or the device reports no
  battery (`packNum == 0`) — it has none that could still deliver

In this state the existing runtime `min_output_limit` is used as the
standby/wakeup `outputLimit`. If a device is already at that value, no write is
sent. If it is not, the EMS writes the value once and then suppresses further
`outputLimit` writes until the state is left.

Night/minSoc idle is a control-idle state, not a system-idle state. The EMS loop
continues to fetch device state, process runtime state, publish dashboard
telemetry, and expose status and safety visibility. Only repeated output-control
writes are suppressed after the optional parking write.

The idle state is left as soon as any controlled device reports positive PV on
`solarInputPower` or one of `solarPower1` through `solarPower4`. The output
control memory is reset so the normal controller initializes from fresh
telemetry.

It is also left, and not entered, while an AC charge is running. A device with
no PV input and an empty pack reports exactly the idle values above while the
surplus it is meant to [charge from AC](../ac-charging.md) leaves through the
meter, so the idle would return early every cycle, before the charge decision
is reached. The charge decision therefore also runs while the idle holds, with
nothing commanded and the raw meter reading as its load: the same
`entry_confirm_cycles` of the last `entry_window_cycles` observations, the same
freshness rule for the meter and the same hourly entry limit. When it enters a
charge, the next cycle leaves the idle with `reason=ac_charge_surplus`. One
export spike therefore never ends the idle, and the idle is never left in
anticipation of a charge that is then not taken.

A running charge always holds the idle off. Its way back belongs to the charge
decision, which stops the devices and logs why — including
`ac_charge_stopped_stale_meter` — and an idle entered mid-charge would skip it.

The idle parks only devices that may supply the house, and it ends the cycle
before any other write path. A device forbidden to discharge
(`ac_discharge_enabled = false`) is therefore never parked, but it is still
sent the exit it is owed while the idle holds: the exit to idle
(`outputLimit = 0`) to the EMS's own charge it has not left, again once per
resend window, and the one exit to an AC input found at start. Each is logged as
`night_min_soc_idle_charge_exit_write`. A device forbidden to discharge that
still has an output, such as one the runtime switch forbade while the idle had
it parked, leaves the idle's set and gets `outputLimit = 0` (not while it is in
AC input), logged as `night_min_soc_idle_discharge_forbidden_write`. Nothing else is written to such
a device.

## No Export Capacity Hold

If house load is positive but no active online device currently has export
capacity, the EMS does not add that load to `commanded_total_w`. This prevents a
night or blocked-battery state from ramping the global target to
`max_total_power` when no device can actually serve the load.

The hold uses:

```text
standby_total_w = min_output_limit * active_online_device_count
```

With two active devices and `min_output_limit=10`, the global target is held at
`20W` instead of integrating toward `800W`. Once PV, discharge capability, or
current output is observed again, the normal fast output controller resumes.

## Grid Meter Unavailable Hold

When a grid-meter read fails, the meter client still returns its last good
value. The EMS does not integrate that value: while the meter reports a failed
or stale read, `commanded_total_w` is held where it was and the load filter is
cleared, so the target cannot ramp to `max_total_power` on a reading that no
longer changes. When there is no commanded total to hold — the first cycle after
startup, after night/minSoc idle or after control is switched back on — it is
seeded from what the devices are doing and held there; a held reading is never
integrated, and never counts as a charge-entry observation. The log shows `event=grid_meter_unavailable_holding_target`
when the hold starts and `event=grid_meter_recovered` when a fresh reading
arrives.

That seeded hold is a deliberate change, and it applies with AC charging off as
well: it is not part of the charge feature. Earlier releases integrated the
held reading into the fresh total on that one cycle and wrote the result, so
switching control back on, or leaving the idle, during a meter outage applied
the stale reading once before the hold began. Now the devices keep the
`outputLimit` they already have — or their output where none is set, never
above `max_total_power` — until a fresh reading arrives. The hold cannot wind
up and never commands more than the devices were already set to deliver; what
it gives up is following a load that changed while control was off, until the
meter is back.

Holding is not parking: devices keep their last output while the meter is down.
If a long meter outage must stop discharge, disable the EMS
(`emsctl.py system disable`) until the meter is back.

## PV-First Allocation

When PV can cover the requested target, the EMS allocates output using PV-first
weights and PV-only limits.

PV-first weights can include a charge-balancing bias. When SOC spread is above
the configured deadband, fuller batteries receive more PV-first output weight
so lower-SOC batteries can keep more local PV for charging. The allocation still
uses each device's PV-only limit.

If PV-first allocation leaves unmet demand, the EMS may top up from battery only
on devices that:

- can export
- can discharge
- have SOC above minSoc
- have target headroom

When battery top-up is used, the final constraint pass keeps the normal device
and capability limits but does not clamp the intentional top-up back to the
PV-only limits.

Unmet demand below a microwatt is what float rounding leaves of a split target,
not demand: it starts no top-up, and the PV-only limits stay. Python 3.11 and
3.12 round that split differently, and the EMS decides the same on both.

## Battery Care

The SolarFlow 800 Pro 2 holds its battery at minSoc with a discharge floor
(`socLimit 2`) and lifts it as soon as the SoC is one point above minSoc. A few
watts of PV, or the SoC estimate relaxing at rest, are enough for that. Given its
full share then, a device delivered 600-800 W and was back on the floor within
25 s, where the firmware draws about 1.2 kW from the grid for a few seconds. The
loop repeated every 10-13 minutes. That point fell after only 5-6 Wh, not the
29 Wh it holds: near the floor a high current makes the cell voltage sag, and
the SoC estimate follows the voltage. A slow standby drain past the floor in
the same night caused no burst.

So battery care (`battery_care`, on by default) lets the battery share of a
device grow with the square of its distance from minSoc (`d = SoC - minSoc`, the
device's own current minSoc, so winter raises count) until the full point. The
device keeps its PV, and its battery adds the larger of a margin above the PV
and its share of the curve:

| `d` | Most the battery may add to the device's PV |
|---|---|
| up to `pv_only_points` (1) | the PV margin; nothing without PV |
| one point past it | `min_discharge_w` (50 W), or the PV margin where that is more |
| up to the full point | `min_discharge_w` + (`max_power` − `min_discharge_w`) × ((`d` − `pv_only_points` − 1) / (full − `pv_only_points` − 1))², or the PV margin where that is more |
| from the full point | unrestricted |

The PV margin is `pv_margin_percent` (20 %) of the PV, at least
`pv_margin_min_w` (35 W), and never more than the PV itself (owner
2026-11-14). PV changes from one cycle to the next; delivering exactly the PV
would flip the pack between charging and discharging with every change of the
sun, so the battery gives a little more and keeps discharging gently. Across
the recordings of 2026-11-13 and 14 the PV rose by more than 20 % between two
cycles in 0.7 % of them. Below the minimum the margin would fall under what the
loop rewrites (2 W per device, 5 W on the total) and under the whole-watt PV
reading. Capped at the PV itself, a few watts of PV noise at night release no
battery power. So one point above minSoc a battery never gives full power:
with 20 W of PV it may add 20 W, with 100 W 35 W, with 300 W 60 W, and nothing
once the sun has gone. In the evening its share falls with the PV, and at night
it rests, without a switch between day and night.

The full point is `winter_full_points` (4) while [winter mode](../winter-mode.md)
is in effect (switched on and in one of its months), else `summer_full_points`
(3). `min_discharge_w` is the foot of the curve, so a long ramp does not leave
the points close to minSoc at a few watts; `0` leaves the first point its PV
margin only, and it is never more than the device's `max_power`. For an 800 W
device, on top of its PV:

| `d` | 1 | 2 | 3 | 4 |
|---|---|---|---|---|
| summer (full at 3) | PV margin | 50 W | full | full |
| winter (full at 4) | PV margin | 50 W | 238 W | full |

One point above its minSoc the battery rests at night: the EMS asks for no
battery power in the last point before the firmware floor and leaves it to the
slow standby drain, which crossed onto the floor without a burst on the night of
2026-11-13. In daylight that point gives the PV margin, so a battery may reach
its floor there under a small discharge; whether the firmware draws from the
grid at a crossing of 10-60 W is not known (it did once at 42 W, 2026-11-13
12:56). On the second point it may give 50 W, and from the third full power in
summer. In winter the battery spends long hours in the middle of its range,
where the flat LFP voltage curve makes the SoC estimate least reliable, hence
the longer ramp. It is a ceiling, not a target: a house that needs 5 W from the
battery gets 5 W. It applies to discharge only: AC charging, a device in the
`ac_input` role and the full-charge assist are not held by it. A battery at or
below its minSoc gets no margin: it delivers its PV, and the firmware floor holds
the rest.

A battery without PV of its own (the energy class winter mode reads from the
catalogue model and `pv_kwp`: the AC models, or a PV model with `pv_kwp: 0`) has no margin: it rests one point above minSoc and follows the
curve above. Nothing but charging and its SoC estimate relaxing at rest lifts it
off its floor, so it also has a swing lock (owner 2026-11-14): once it has
reached its floor (a SoC at or below minSoc, or the firmware's floor flag at
most one point above it) it rests at every point until it has taken 30 Wh of
charge since then, from the grid or from an external inverter's surplus, and
has left the floor; charge taken while it still reads its floor counts. A point gained at rest releases
nothing, and the battery does not swing between its floor and the point above
it. A minSoc lowered below the floor the lock last saw releases it, even while
the firmware's flag lingers, since the battery is then no longer on its floor; a
minSoc raised above the SoC arms it.
The charge is summed from the pack's charge power in fresh readings only: an
offline device's cached reading, a reading whose pack count is 0 for a moment
and a step longer than two minutes or twice the loop interval, whichever is
longer, count nothing, so none of them releases it,
and a reading without a reported minSoc or with a SoC of 0 arms nothing. The
lock is followed on every cycle's readings, during the night idle and while
battery care is off too. A restart starts without a lock until the battery next
reaches its floor.

- What a held device cannot deliver goes to the other devices by their usual
  battery weights; what none of them can deliver comes from the grid. The
  redistribution of clamped power never lifts a device above its ceiling, and
  neither does the device ramp: a ceiling that drops applies in the same cycle.
- While a battery above its minSoc is held, the total the integrator may ask
  for is held to what the allocation can hand out this cycle: nothing to a
  device that may not export, a held device its ceiling, one that cannot
  discharge (no battery, firmware floor) its PV, the rest their rating,
  offline and switched-off devices included, whose share the allocation keeps;
  no device counts below what it delivers now. A ceiling that rises then does
  not release a wound-up total onto the device.
- `min_output_limit` does not lift a device above its ceiling between minSoc
  and the full point: within `pv_only_points` a device without PV gets
  `outputLimit 0`, not the standby floor, and with a little PV its PV and
  margin even below the floor; an installation where `outputLimit 0` means stop or
  sleep sees that state, and the next ceiling above zero wakes it. Two
  exceptions keep the full floor: a battery at or below its minSoc, which the
  firmware floor already holds (night idle parks it there too), and a device
  this EMS was charging when the cycle began, whose exit a lower value would
  not write.
- A battery whose Max-SoC to minSoc window is narrow reaches full power by the
  middle of that window, so the ramp never takes the whole of it, but never
  before two points past `pv_only_points`, so the first point keeps its
  `min_discharge_w`.
- A device without a battery (`packNum 0`), without a Max-SoC, or reporting SoC 0
  without a confirmed pack is never held.
- `battery_care.enabled: false`, or a full point of 0 for the season, switches
  it off, which is the behaviour before it. A full point at or below
  `pv_only_points` makes the ramp a step: the PV margin up to `pv_only_points`,
  unrestricted above it. All points stay within 0-50, `min_discharge_w` and
  `pv_margin_min_w` within 0-5000 W, `pv_margin_percent` within 0-100 %. All
  seven keys are runtime
  settings (see [runtime-state.md](runtime-state.md)); the control explanation
  names a held device with the limiting reason `battery_care`, and the
  dashboard's `battery_care_active` rule (**Battery care** under **Active
  rules** on the Overview) names every device held in the last cycle.

The integer SoC can move by one point and back; the ceiling then moves with it,
with the summer defaults by up to the step from 50 W to full power.

## Full-Charge Assist: The Day's PV First

A running [full-charge assist](../battery-full-charge-assist.md#the-days-pv-first)
takes the battery's charge from the device's own PV until `force_time` on the
day it started, and for its whole run without its AC charge mode. It claims
nothing then; the device stays in output control under a ceiling that joins
battery care's (the lower of the two holds): the device's PV above the charge
ceiling it reports, 0 without a reported ceiling, all of its PV when it reports
0. Where that ceiling holds part of the PV back, the PV-first split offers no
more of the device's PV than the ceiling, gives that PV priority as it does a
full battery's, and leaves the device out of the PV charge balance, so the other devices' PV and batteries cover the house; what
neither covers comes from the PV the balance kept back for an emptier battery
(see [Configuration](configuration.md)). Battery care's caps never bound the
offer: they are at least the PV. The standby floor
follows that ceiling, at minSoc too, unless the EMS is
charging the device; only the [night idle](#night--minsoc-idle) still parks it
at the floor, with no PV to lose. The integrator ceiling counts it like battery
care's, at minSoc too. The control explanation names such a device with the
limiting reason `full_charge_assist_solar` instead of `battery_care` while that
ceiling binds, and keeps a winter export hold's reason. From `force_time` on the
assist claims the device for its AC charge as before (see
[Who owns a device's AC direction](#who-owns-a-devices-ac-direction)).

## Devices Without A Battery

Battery presence comes from telemetry `packNum`, and it has three values:
present (`> 0`), absent (an observed `0`), and unknown. A device that never
reports the field stays unknown and is treated exactly as every device was
before this distinction existed. Absence is never inferred from silence, and a
device the EMS has not reached is unknown rather than battery-less.

A device that reports no battery differs in four places:

- **Charge balance.** The PV-first bias asks which device should keep its PV and
  charge instead. A device that cannot charge has no stake in that question, so
  its weight is not biased. Without this it reports SOC 0, reads as the emptiest
  device in the plant, and collects the full penalty permanently.
- **PV-first priority.** It shares the priority a full battery gets, for the same
  reason: PV it is not allowed to export is lost rather than stored. The
  priority is exclusive — those devices are served first and the rest share the
  remainder, so whoever holds it is expected to deliver it. A device the EMS
  cannot write to this cycle — offline, disabled, or on a transport whose write
  gate is closed — will not follow a claim that moves it, so its claim is capped
  at what it is currently delivering. A battery that filled up while being
  commanded keeps its claim; one that was never commanded claims nothing. See
  "Offline Devices" below.
- **Battery top-up and battery balancing.** It receives no discharge share,
  whatever SOC it reports.
- **State reconciliation.** `minSoc`/`socSet` and the winter reserve are not
  applied to it, because there is no battery window to manage.

Its own `max_power`, the system `max_total_power`, ramps, `min_output_limit`,
the write deadband and every write gate apply unchanged.

## Battery Balancing

Battery discharge is weighted by usable battery energy:

```text
usable_percent = max(0, soc - minSoc)
weight = battery_kwh * usable_percent / 100
```

This favors devices with more usable energy while avoiding devices at or below
their discharge floor.

## AC Charging From Surplus

On by default (`ac_charge_control.enabled`). A device charges
only if every one of these agrees: the feature, the device's own
`ac_charge_enabled`, a hardware model whose AC charge path is established,
current telemetry that allows charging, the device being online and enabled, and
nobody else owning its AC mode. Any single no is enough.

### Direction

Entry and exit deliberately measure different quantities.

Before charging there is no charge to observe, so the signal is the surplus the
discharge side could not absorb: the integrator sits at its floor and the
filtered load is still negative. Entry needs
`ac_charge_control.entry_confirm_cycles` of the last `entry_window_cycles`
observations to show that — five of seven by default. The output the chargeable
devices feed out at that moment — the standby floor — is added back first: it is
export that stops when they switch direction, not surplus they could take.

Counting observations rather than averaging them is deliberate. A mean lets
height substitute for duration: one spike ten times the threshold averages to a
sustained surplus and would move a relay for something already over. Counting
within a window rather than in a row is equally deliberate: one brief dip costs
a single observation instead of discarding the whole confirmation.

Once charging, that surplus has been consumed by the charging itself and the
meter reads roughly balanced (at the [grid target](#grid-target)), so the exit
reads the desired total instead —
the commanded charge plus the current load, **before** the ramp limits how far
it may move this cycle. Reading the ramped value would make an exit that is
meant to be immediate wait for the ramp.

The exit is confirmed, and bounded. A charge ends once
`ac_charge_control.exit_confirm_cycles` of the readings since it began -- two by
default, counted within the same `entry_window_cycles` window -- showed no
surplus left (a desired total at or above minus the stop threshold). A fridge
compressor's inrush is one reading and no longer ends a charge (discussion
#460). Until the count is reached the direction is held and the charge winds
down, but every device the regulator last sent into the charge keeps at least
`ac_charge_control.hold_charge_w` (25 W, never above `min_device_charge_w`): a target of 0 W is `acMode` 2, the
direction change the count exists to spare (issue #458). The direction is held
the same way on any cycle of a running charge whose total is not below zero,
such as a held reading after the total was wound down. Only readings the
regulator uses are counted: a cycle that repeats a reading, or a reading the
[write dead time](#dead-time-after-a-write) or a
[direction change](#dead-time-after-a-direction-change) holds, holds the charge
without counting. A cycle on which the meter serves its last value is judged
on the total from before and counts like a used reading, until the meter is
stale and the charge ends. The way *back*
stays bounded, because failing closed on it would leave hardware drawing from
the grid: an import of at least `exit_import_w` (1000 W by default; 0 off) --
the import plus what the chargeable devices still feed out beside the charge,
the same figure the entry judges -- ends a charge at once, a held reading's own
import included, and so does every reason the charge is no longer possible -- the
feature or the device switched off, the meter stale, nothing chargeable. With
`exit_confirm_cycles` 1 a charge ends on the first reading without surplus,
held or not. A meter slower than the loop shows a change only
with its next reading.

### Leaving a charge

The first discharge after a charge is what the house draws. Until a device has
switched, the meter still carries the AC input it draws, and the device feeds
out none of the discharge commanded to it; both stop the moment it switches.
Integrating that reading counted the charge as house load, and the filter kept
it for cycles after. Measured on an 800 Pro 2 on 2026-10-04 with a 100 W house:
a 243 W charge was left with 82 W and followed by 284 W and 244 W, about 180 W
exported for ten seconds, and a restart over a 300 W charge sent its exit with
400 W.

So while the system is out of the charge direction and a device is leaving a
charge, the discharge total is not integrated but sized:

```text
commanded_total_w = device output + grid - AC input of the devices leaving
```

held to `max_total_power`, and to the standby total while no device has export
capacity, as the integrator holds it. A device is leaving from the cycle the
EMS ends its own charge — the regulator's exit, the exit on disable or to a
claim, all of which keep the EMS's charge on record until the device reports
that it left — or owes it the one exit to an AC input found after a start, and
until the current of that charge has run down: a device that reports the exit
taken (`acMode = 2`, no `inputLimit`) still draws for about two seconds. The
cycle the last of them is first seen out of the charge is sized the same way,
so the filter does not carry the step into the cycles after it. The filter
starts again from the sized total each time, and regulation integrates from
there once the devices have left. This is the mirror of the entry, which adds
back the output that stops when the devices switch. A held meter reading sizes
nothing.

A device's discharge ramps from zero, not from the charge it left. Once the
exit is decided it goes out at once, and measuring the per-device ramp from the charge held the
first discharge after a 1000 W charge at zero while the total said what the
house draws, a difference the integrator then wound up into export.

### Why the zero crossing is quiet

Idle and discharge are the same AC mode, so a target crossing zero moves no
relay. The mode boundary sits at `charge_start_w`, far from zero. A load
oscillating around zero produces no direction change at all.

The band's lower edge is derived, not configured:

```text
stop = max(0, charge_start_w - charge_hysteresis_w)
```

A configuration whose stop threshold sits above its start threshold cannot be
expressed.

### Switch rate

Hysteresis alone cannot bound the switch rate — a surplus swinging wider than
the band crosses both edges. What bounds it is the asymmetry (an exit on two
readings, an entry on five) and `max_charge_entries_per_hour`. Reaching that cap is
logged as a warning rather than silently applied: it means the thresholds do not
fit the installation.

### Allocation

The charge total is split by absorbable energy — `(max_soc - soc) x battery_kwh`
— which is the mirror of the discharge side's usable energy above the floor. It
uses the same weighted allocation primitive, so there is one allocator with two
weight functions rather than two allocators. Each device is capped by
`max_charge_power_w`, or by its output limit when that is left at 0.

### Firmware-owned charging

A device the firmware itself put into AC charge is left alone: the EMS neither
writes its mode nor its charge power. This is recognised from telemetry — the
device is in the charge mode and charging, or in the charge mode with a charge
setpoint while current has yet to follow (the ~2 s settling window), the
battery is at its floor, and the EMS did not ask for the charge — rather than by
reimplementing the firmware's trigger, which is a threshold the EMS does not
own. The state reconciler follows the same judgement: it used to judge the
settling window on its own and wrote `acMode = 2` into a charge the firmware was
starting. A charge mode with no setpoint is not a charge.

"Did not ask for it" is read from two records of the EMS's own charge: the
regulator's last target, and the device's transport's record of the charge it
put on the wire. The second outlives what the first does not — the reset of the
output memory when control is switched back on, and the zero a device is given
while it cannot be reached — so the EMS's own charge is never read back as the
firmware's. It ends only when the device reports that it left the charge after
an exit (out of the AC-input direction, the exit's `inputLimit = 0`, or a charge
at a setpoint the EMS never wrote), not when the device answered the exit: a
device still charging at the EMS's setpoint after an exit it did not carry out is
the EMS's own, and is sent the exit again once per resend window (30 s). The
exit counts as sent once the device answered it, accepted or rejected with an
error, and the one exit to AC input found after a start (below) keeps the same
window whether the device accepted or rejected it; only an exit the transport
could not deliver is due again at once. Between exits, while the resend
window is open and, after three exits that only grid draw followed, until the
charge is left to the device, every other output target waits -- except a
safety reduction below the target the last exit carried: a stop to 0 W, or a
cut by the safety margin (300 W on the local API, `safety_preempt_margin_w`
over MQTT), goes out at once (K23). It is the device's target, not an exit, and
keeps the last exit's window and count, so the charge is still left to the
device when it would have been. Over
MQTT a changed target still replaces an exit in flight at once; every MQTT
command carries the direction, so that is an exit too. The shutdown release is
the last command and is sent whatever the window says. The same release after
three failed cycles in a row (R1-1) is not the last command: it keeps the
window of the record the charge is on, so a device that charges on is sent it
again once per window and one that reported it left is sent nothing more.

Telemetry alone cannot say who put a device into AC input, so the EMS also asks
whether it can tell. It can when it saw the device out of AC input (or in its
own charge) since the process started, when a claim that outranks the unproven
one holds it there — an operator's AC-input role, a maintenance routine —
and once the device took the exit (below); then a
charge at the floor is the firmware's from the first cycle. A failed read or an
offline spell does not change that, because the transport's record of the EMS's
own charge survives the gap. It cannot tell after a restart: a stop by SIGTERM
or SIGHUP leaves the EMS's charge running on purpose, so the process before may have left
it drawing from the grid. A device found in AC input — above the floor as at
it, charging or not — therefore stays with the power command until the device
takes the exit (`smartMode = 1`, `acMode = 2`, `inputLimit = 0`, the target as
`outputLimit`): until a report after it shows the device out of the charge, or
charging at a setpoint it did not show when the exit went out. Answered and not
taken, the exit goes out again once per resend window (on MQTT not while a
command is still in flight), three times in all, a count the transport keeps
and never sends past; then, once the last window has passed, the AC input is
its holder's, logged once as `ac_charge_start_exit_unconfirmed`, because a firmware
that puts its protection charge straight back at the same setpoint cannot be
told from a device that ignores the exit. The exit travels on the transport's
own write gate and not behind
`allow_state_reconciliation_writes`: the regular write, the night idle's park
write, and the night idle's exit to a device it does not park alike, whatever
`outputLimit` the device still shows and inside the write deadband too. A
disabled device, and every device while control is switched off, gets it as
its final command (`ac_charge_ended_on_disable`, `charge=unproven_charge`):
the claim stands the state reconciler down until that exit is taken, so
waiting for the device to be enabled again left it with neither. With its write
gate shut — dry run, simulation — the EMS cannot write the exit at all, and the
AC input is its holder's from that cycle on. A device in AC input again after
it took that exit, or still after the third attempt, is someone else's: at the
floor the
firmware's protection charge, respected with nothing written until it leaves
that state; above the
floor an app's or a schedule's, which gets what it got before charging existed
(below). The provenance is process memory and never written to runtime-state
(owner decisions 2026-10-04). A device the EMS could never have charged — the
feature or the device's switch off, or a model without an AC charge path — gets
no such exit: no charge on it can be the EMS's own, so its floor charge is the
firmware's from the first cycle, and above the floor nothing changes.

Above the floor, AC input the EMS can attribute to someone else — an app, a
schedule — is taken back by the normal acMode reconcile where state
reconciliation is allowed, and over MQTT by the next power command, which
carries the direction. The local-API power command does not: it writes such a
device the bare `outputLimit` it ignores, measured against that `outputLimit`
rather than against a charge the write cannot end, so the value is not repeated
every cycle.

### Who owns a device's AC direction

Every cycle each device gets a default claim of `ac_output`, whose desired mode
is `acMode = 2`, and the state reconciler writes `acMode` whenever telemetry
disagrees with the winning claim. A device the regulator is charging therefore
needs a claim of its own, or the reconciler writes `acMode = 2` once per loop
against the power command writing `acMode = 1`.

It writes only over a mode it knows. A report without `acMode`, or with a
value other than `1` or `2`, is an unknown mode, not `0`: over it only a role
the operator set in runtime state (`emsctl device WR1 ac-mode output`, the
dashboard's AC role) is written. The default claim and the full-charge assist
write nothing, and `unknown_ac_mode` is logged once per device until the mode
is known again (K10, owner decision 2026-10-12). Raw samples from two 800 Pro 2
over 14 days carry `acMode` only as `1` or `2`.

A claim whose `desired_ac_mode` is `None` writes no `acMode`, and the
reconciler skips it. For three such claims it means *the power command owns
this device's direction*:

| Claim | Priority | Raised when |
|---|---:|---|
| `regulator_charge_intent` | 100 | the EMS commanded this device a charge last cycle |
| `firmware_charge_intent` | 50 | the firmware charges an empty pack by itself |
| `firmware_charge_intent` (`unproven_charge`) | 50 | AC input nobody can attribute, found after a start, above the floor or at it; the power command writes its exit until the device takes it, three attempts at most |

An operator park (150) and maintenance (200) outrank all three, so either still
takes a device away mid-charge.

The full-charge assist's direction hold (`battery_full_charge_assist`, 200) is
a fourth, and under it nobody owns the direction. It stands while the assist's
charge is open on its record and the report carries no known `acMode` and no
charging `acStatus`, so the direction cannot be read. It keeps every claim
below it, a role the operator set included, from writing `acMode` over the
unknown mode into that charge, and the device takes no regulator charge while
it stands. Output control is as the best claim below it has it: the
regulator's under the default claim, nobody's under an operator park; the
regulator's target then reaches the device only as the bare `outputLimit` a
device in AC input ignores. The direction is written again only by the exits
on the assist's record -- a switch-off's, a stop's, a release after failed
cycles -- or by the assist itself once a report carries `acMode` (see
[battery-full-charge-assist.md](../battery-full-charge-assist.md#over-a-report-without-a-field-it-writes)).

### A full device passes its PV to the charge

A Zendure device whose battery is full and whose `gridReverse` is `1` (the
Zendure app's export switch; the switch writes nothing else, checked on a
SolarFlow 800 Pro 2 on 2026-11-24) passes all its PV to its AC output and
ignores the `outputLimit` it is given: the firmware's bypass. A report of a
full SolarFlow Pro shows it (Zendure-HA #1667): `outputLimit` 204 W, output
635 W at 674 W of PV. With `gridReverse = 2` the same device curtails its panels
to the limit. The bypass itself is seen only in that report; it has not been
measured here, on the SolarFlow 800 Pro 2, 800 Plus or 2400 Pro. Not measured
on our own hardware either: whether a limit above the PV draws on the battery
during the bypass, and whether `inverseMaxPower` caps the bypass. A PV device
without a battery (`packNum = 0`) cannot store its PV for good and is taken
like a full one; how its firmware takes the switch is not measured.

The EMS uses the bypass only while another device can take that PV in
(`ems/zendure/surplus_export.py`):

- It allows the export (`gridReverse = 1`) on at most
  `ac_charge_control.surplus_export_devices` devices that cannot store their
  PV -- battery full, or none -- (default 1) while another device may charge
  from AC and is not full; the first one waits for
  `surplus_export_min_headroom_percent` of room in that device. A device keeps
  its place while it stays full or within two points of its ceiling, so a SoC
  flickering at the top does not switch it with every report, and is no taker
  meanwhile; free places go to the full device with the most PV. A device not
  yet allowed needs more than 50 W of PV, and one allowed keeps it while it has
  any, so a PV reading flickering at dusk does not switch it; nothing switches
  at night. A taker lost while the export is allowed ends it only after 60 s
  while a device that may take PV in and has room is still there -- its charge
  eligibility can flicker; AC charging, the device or its permission switched
  off, an operator role or the full-charge assist taking it, or the taker
  full, ends it at once.
- It refuses the export (`gridReverse = 2`) on every other device it manages,
  and on all of them when every battery is full, AC charging is off, or the
  installation has one device. A device whose `ac_discharge_enabled` is off,
  or that is switched off, is never allowed; an export the EMS allowed it before
  is refused again, one set in the app stays.
- A device that may charge is not one that does: a surplus below
  `charge_start_w`, or the hourly entry cap, starts no charge. An export the
  meter shows, also beyond the [grid target](#grid-target) (more than 25 W,
  or a meter without a reading) that no charge
  follows within the grace -- three charge-entry windows at the loop interval,
  at least 120 s -- is refused for `surplus_export_hold_minutes`. While the house takes all the PV nothing
  leaves, and the export stays allowed.
- A charge that takes less than the bypass passes leaves the rest to the grid.
  With `surplus_export_limit_w` set, feed-in above it for
  `surplus_export_limit_seconds` while a device passes its PV refuses the
  export for `surplus_export_hold_minutes`. Off by default.
- `surplus_export_devices: 0` stops the EMS setting the switch: an export it
  allowed is refused once more, otherwise the device keeps the value last
  written, by the app or by the EMS.

The switch is written like the device settings: over the local API only, to an
identified model the catalogue gives PV inputs whose report carries
`gridReverse`, behind
`allow_state_reconciliation_writes`, and nothing while the EMS or the device is
switched off. An AC battery without PV inputs, and the 4000 Mix AC+, whose
inputs the catalogue does not name, are not switched: they keep the value last
written, by the app or by an earlier release that refused it there, and still
take the PV in. While the report does not show it, it goes out again after 30 s,
three times, then after an hour. Where the EMS stops supervising a device it
allowed the export on, it refuses it once more behind the write gates alone,
as it ends a charge it started: control or the device switched off, failed
cycles that return the charges (while they last, nothing is allowed, so a cycle
failing after its writes does not switch it back and forth), and every stop
the EMS takes part in. It writes the refusal whatever the last report shows: a
report fetched before an allow took effect still shows the refusal. Unlike a
running charge, which a requested stop keeps and which ends at its SoC ceiling,
an allowed export would never end, so a restart refuses it too and the next
start allows it again; a killed process writes nothing.

What the bypass passes beyond the house shows on the meter as export, and the
[AC charge regulator](#ac-charging-from-surplus) charges it into the other
device. The device in bypass is no actuator then:

- **It is taken for one** when its export is allowed, it cannot store its PV
  (battery full, or none) and it delivers more than its limit plus 25 W from as
  much PV; it stays one until its export is refused or it can store again. The
  PV tells it apart from a battery lagging a lowered limit, which an AC battery
  left at the app's switch would otherwise be taken for. `pass` and `reverseState` are recorded,
  not relied on: their meaning is documented nowhere, and `pass = 2` was seen on
  a device at its `minSoc` floor whose limit still held.
- **It gets no allocation.** The integrator's total is what the other devices
  deliver, so the discharge side reaches its floor and the charge can start.
  `max_total_power` less what the devices in bypass deliver is what the others
  may share. Sizing the total when a charge is left counts only what the devices
  outside a bypass feed out.
- **It is told what the house draws beyond the other devices' targets**,
  within what `max_total_power` leaves beside theirs, split by output between
  several and held between `min_output_limit` and its `max_power`, so the
  limits add up to no more than the house or the installation takes but for
  the standby floor each device in bypass keeps. A device the EMS does not
  command counts at what it was last given, one held at its share at that
  share. Not
  capped at what it delivers now: a device that follows its limit after all --
  no PV left, or a firmware whose battery adds to it -- must be told more again. A written 0 W can end a bypass, so a `min_output_limit` of 0 risks
  it. When the bypass ends it falls to what the house needs, and only the charge
  it fed drops out; the charge exit goes out as the exit count allows. Outside a charge, the share
  it was told is added back to the integrator's total, so it goes on feeding the
  house rather than dropping to the standby floor. Its writes are left out of
  the [write dead time](#dead-time-after-a-write): it follows none of them.
- **It stays out of the charge it fed** -- its eligibility, the charge capacity
  and the devices counted as taking PV in; a device allowed to export stays out
  of a charge that is about to start as well. Leaving full it may charge at once,
  and the running charge would turn it to AC input: its relay moves and the
  surplus it fed ends with it. Until that charge ends it also keeps the share it
  was last told rather than the standby floor the charge direction gives a
  device that does not charge.

The dashboard names such a device's limit `surplus_export`. InfluxDB records
`pass_state`, `reverse_state`, `grid_reverse` and `surplus_export` per device,
and `surplus_export_w` (what devices in bypass deliver beyond their limit) and
`ac_charging` on `ems_runtime`; an existing installation's downsampled buckets
carry them once the EMS has brought its downsampling tasks up to date, by
itself while `influxdb.auto_sync` is on, or after `emsctl.py influx sync`.

## Deadband

The EMS compares the calculated target with what the device is currently doing,
on the same signed axis as the target: the measured AC input (negative) while it
charges, otherwise the runtime `outputLimit`, falling back to current output
when that is missing or zero. A charging device reports `outputLimit` 0 and no
output while drawing hundreds of watts, so a discharge-only reference would read
it as idle — and "switch this device off" would then compare 0 against 0 and
skip the write that stops the charge.

The measured AC input is that reference only where a non-negative write can end
the charge: the EMS's own charge, the one exit to an AC input nobody can
attribute, and every command on a transport that carries the modes with it
(MQTT). On the local API a device someone else holds in AC input gets a bare
`outputLimit` that cannot end that charge, so it is compared by its
`outputLimit`, as it was before charging existed, and the same value is not
written every cycle. A device that reports the output direction written and no
charge setpoint has taken the exit; the current it still shows for about two
seconds is the tail of a charge it left, not one to end, so the exit is not sent
a second time.

Small changes below `deadband` are skipped, except the one exit to an AC input
nobody can attribute: a device held in AC input with nothing drawn shows no
change against an idle target, and skipping it would leave the device there
with the state reconciler stood down for that exit.

## Offline Devices

If a device cannot be read, the EMS may use a cached state, or a zero fallback
when no cached state exists, so the loop can continue safely. Offline devices
are marked offline and skipped for output writes. A read that raises an error
instead of returning no state is logged as `device_fetch_failed` with the
device's name; an exit raised during a read is not absorbed.

Cached telemetry is last-known data. Offline does not automatically mean the
device is currently producing `0W`; it means the EMS does not have fresh device
telemetry for that cycle.

An offline device keeps the role its claims give it: the operator's runtime
role, the full-charge assist's and the regulator's claims are resolved as for a
device that answered, and a charge the firmware runs by itself, which only a
report shows, is carried from the last cycle. A device parked in AC input
therefore gets no share of the output while it does not answer; before, it fell
back to the default `ac_output` role for every such cycle, and the allocator,
which keeps an offline device in the allocation on its cached state, gave it
one. Nothing is reconciled for a device without a report.

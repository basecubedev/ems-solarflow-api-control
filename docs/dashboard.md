# Live Dashboard

The EMS includes its own dashboard, published on the host only:

```text
http://127.0.0.1:8080
```

The EMS publishes this port on the host only. With an Admin Console, the
dashboard's pages are part of the console's app at `http://<host>:8090`.

The dashboard is read-only by default. Runtime write mode is unavailable until a
local dashboard password is configured. There is no default password. The
password can be created two ways: on the **Admin Console** first start (in the
browser — it is the shared EMS/Admin password), or with
`emsctl.py dashboard set-password` (see [Dashboard Write Mode](#dashboard-write-mode)).
Both write the same `config/dashboard-auth.json`; the EMS Dashboard's own web UI
does not create it.

The address opens the dashboard's pages — **Overview**, **Devices**,
**Consumers**, **Energy**, **Analytics**, **Control**, **Schedule**, and under **System** **Diagnose**,
**Logs** and **Maintenance** — in English, German, Dutch or French. The
[step-by-step guides](user/dashboard/index.md) walk through each of them; this
page is the reference for what they show, how they are configured and the API
behind them. The previous Classic dashboard has been removed, and since
v0.11.0 its `/classic/` and the earlier `/modern/` addresses answer nothing. A browser too old for the
dashboard (no Popover API: before Chrome or Edge 114, Firefox 125 or Safari 17)
is sent to `/unsupported.html`, which says so. A page left open across an
update reads `/build.json` again every ten seconds and whenever its tab comes
back into view or gets the focus; once it names another build, the page loads
again by itself, or, while a dialog is open, a field holds the cursor, a
schedule rule is being written or a restore is being prepared, shows **New
version** in the top bar, which reloads at once when clicked, and loads again
by itself once that is over. A build file that does not answer at first is read
again until it names the page's own build.

![The dashboard's Overview page: the status tiles, the live energy flow, the batteries, active rules, today's energy by the hour and the power chart](assets/preview-aggregated.jpg)

## Control Page

The **Control** page shows the decision of the last control cycle in one
sentence and eight figures, the runtime settings (see
[Dashboard Write Mode](#dashboard-write-mode)), the six stages from the
measured load to the command (**How the target is made**), and **Decision per
device**: each inverter's five stages from its inputs to its write, with the
reason a device is held back. See [Control pipeline](user/dashboard/control.md).

![Control page demo screenshot with the current decision, the runtime settings cards, the six pipeline stages and the decision per device](assets/preview-control.jpg)

## Devices Page

Controllable devices (local-API inverters and write-enabled Zendure MQTT
inverters), telemetry-only Zendure MQTT devices and external devices read over
MQTT (see
[External Devices over MQTT](technical/configuration.md#external-devices-over-mqtt-external_mqtt))
all appear here. A telemetry-only device — one streaming telemetry but not
enabled for output control — carries **Telemetry only** under its name and
omits the **Target** fact, because the EMS reads it but never writes an output
limit to it. Its live PV, output, battery, SOC and limit values still contribute
to the aggregate totals, so a healthy but uncontrolled inverter is never
invisible. A telemetry-only device that reports no charge level — an inverter
without a battery — shows none: its card and its row in the energy flow draw no
SoC, and the average SoC leaves it out rather than counting an empty battery.
Any device that
reports no battery packs, controlled or not, such as a SolarFlow 800 without
battery, is left out the same way, here and in the Analytics SoC.

What a device has decides what the Overview and the energy flow draw. The live
snapshot names it per device in `devices.<name>.hardware` as
`{"pv": true|false, "battery": true|false}`, from the device's energy class,
the one the winter plan reads: the battery is absent once the device reports
no packs, PV is absent when the hardware catalogue lists the device's model
without PV inputs or its `devices[]` entry says `pv_kwp: 0`, and a device that
has said neither keeps both, because a dark array and a silent device read
exactly like none. The model is the one the device's report names, or the
`hardware_profile` its entry pins. An external MQTT device has the parts its
bridge publishes a key for (`solarPower`; `batteryPower` or `batterySoc`).
The Overview draws solar when one shown device has PV and a battery when one
has a battery: without PV the **Battery** tile replaces **Solar now** (with
neither, the row keeps the other three tiles), without a battery the
**Batteries** card goes, and the flow, the today tiles and the
**Power today** chart leave the missing part out. On the Devices page each card,
each row of the flow and the power chart show the parts of their own device.

An E3/DC storage system configured as a read-only device appears the same way,
with **Telemetry only**: PV with its two strings in the **Solar** fold,
**Output** (its inverter's AC power), battery power and SOC, plus a **Grid** value
with the grid power the E3/DC measures. It has no
**Limit** and no **Firmware status** section, because the EMS never controls it
and it has no Zendure firmware states. See
[E3/DC as a read-only device](technical/configuration.md#e3dc-as-a-read-only-device).

Each Zendure device card carries a folded **Firmware status** section below the
main facts. It translates selected Zendure firmware status values into readable
labels instead of raw numbers:

- **AC path** — reported from `acStatus`, using `acMode` to clarify the standby
  direction: `AC output active`, `AC charge active`, `AC output standby`,
  `AC charge standby`, or `AC standby`.
- **SoC guard** — from `socLimit`: `Normal`, `Max SoC reached`, or
  `Min SoC protection`.
- **Battery state** — from `packState`: `Standby`, `Charging`, or
  `Discharging`.
- **DC path** — from `dcStatus`: `DC standby`, `DC battery input path`, or
  `DC battery output path`.
- **Grid** — from `gridState`: `Grid connected` or `Grid disconnected`.
- **SoC calibration** — from `socStatus`: `No calibration` or
  `Calibration running`.

The battery pack count and the AC input limit are main facts of the card when
the device reports them, and so is **Pack state of charge** on a device with
several packs, the emptiest to the fullest pack's own state of charge
(`packData[].socLevel`; the device reports one level for all of them), then **Cell voltage**, the lowest to the highest
cell over the device's packs, with a folded section per pack when it has more
than one, and **Pack power**, what the packs report flowing in or out of
themselves, positive while charging and negative while discharging. It shows a
standby drain of a few watts that the device-level battery power, 0 W while the
device stands idle at its minimum SoC, does not. Only a pack whose state names
the direction counts (charging, discharging, or idle at 0 W); one that reports
power without it is left out rather than shown as charging. **Inverter
temperature** and **Pack temperature**, the coolest to the warmest pack, are
main facts too when the device reports them, over the local API and MQTT alike;
one it does not report is left out, never shown as 0 °C. The folded **Packs**
section lists every pack that reports its charge, its cells, such a power or
its temperature, its charge beside its number (*Pack 1 · 30 %*), its own
voltage and current in a muted line below. The folded **Diagnosis** section,
shown when the device reports any of it, names the battery's states
(`heat_state`, `error_flag`) as **Battery notices**
pills, *None* while all it reports are off, the states that are on in its
title (one by name, several by number), none at all while the device is
offline; then **Battery voltage** (`voltage_v`), **Battery current** (the
packs' `current_a` together, only when every pack reports one),
**Time left** (`remain_minutes`, only while the battery discharges, in hours
and minutes) and **Wi-Fi signal** (`rssi`, only a negative dBm reading). The
live snapshot carries those states and limits as `devices.<name>.heat_state`,
`low_temp`, `derate`, `error_flag`, `charge_avail_w` and `discharge_avail_w`,
`null` where the device does not report them. The card leaves out `low_temp`,
`derate` and what the battery accepts: no device has yet been seen to report
the first, nor the second as anything but off, and the hardware seen so far
reports the accepted power as 0 W while it charges. Analytics shows them in
Expert.
The live snapshot carries the inverter's as `devices.<name>.temperature_c` and
the packs per device as `devices.<name>.battery_packs`, a
list of `{"pack": 1, "cell_min_v": 3.17, "cell_max_v": 3.18, "power_w": 4,
"state": 2, "temp_c": 13.0, "soc": 41.0, "cell_spread_v": 0.01,
"voltage_v": 47.6, "current_a": -0.1, "flow_w": -4.0}`: Zendure's `packData[].minVol` and `maxVol`, hundredths of a volt,
in volts, `null` where a pack reports none or a value no cell can have (outside
1.5–5.0 V, or a lowest cell above the highest); `packData[].power` in whole
watts, whose sign is not a direction (`state` names it), a 16-bit value of 32768–65535 read as the
negative number it encodes (as `batcur` 65535 is −1), `null` outside ±10 kW; and
`packData[].state`, 0 idle, 1 charging, 2 discharging, `null` for any other
value; and `packData[].maxTemp`, tenths of a kelvin like the inverter's
`hyperTmp`, in °C, `null` where a pack reports none or a value outside -60 to
120 °C; and `packData[].socLevel`, the pack's own state of charge in whole
percent, `null` where a pack reports none or a value outside 0–100; and
`packData[].totalVol`, the pack's voltage across all its cells in hundredths
of a volt, in volts (`voltage_v`, `null` outside 5–120 V); `current_a` and
`flow_w` are the size of `packData[].batcur` (tenths of an amp, a 16-bit value
read like `power`) and of `power`, signed by `state`: positive while the pack
charges, negative while it discharges, as the stores keep the battery, 0 for
an idle pack reporting 0, `null` where `state` names no direction;
`cell_spread_v` is `cell_max_v` less `cell_min_v` of the same reading, `null`
without both, and over MQTT `null` while the two come from different change
reports. The
device's `BatVolt` (hundredths of a volt) is `devices.<name>.voltage_v`, `null`
where the device reports none. The card takes the
direction from `state`; the EMS's control does not read either. The packs are numbered from 1 in the order of their
serial numbers, which are not published; adding or removing a pack renumbers
the ones after it, so from then on a number's history goes on with another
pack. The list stays empty unless the report counts its packs (`packNum`),
lists as many and names each by serial, because a list short of one pack would
file another pack's cells under its number, and it is empty for a device that is
offline or whose telemetry is out of date. Over MQTT, where a report sent on a
change carries only the packs and fields that changed, the EMS merges each pack
it has heard of by serial number, field by field, and a report that gives its
`packNum` and lists as many packs drops the ones it leaves out, so a device
numbers its packs once it has heard of all of them, and a swapped pack is
forgotten at the next such report; until then its cells are not numbered. Unknown firmware values are still shown with their raw
value for debugging, for example `Unknown (value 9)`.

When [battery full-charge assist](battery-full-charge-assist.md) is enabled
and a battery-backed device has known assist state, the device card also has a
folded **Full-charge assist** section, open by itself while the assist charges,
with the current status in its title (active, waiting for
state writes or a device report that carries what it writes, unavailable over
MQTT control, assist window active, restore pending, overdue, or scheduled),
last full-charge and next due timestamps, and pending restore steps. Where the
assist set up the schedule itself (when it is switched on, again or for the
first time, and for a device it starts tracking), the last full charge shown is
the time of that set-up: the assist then assumes the battery was recently full.
Devices
without a detected battery, and devices when the feature is globally disabled,
do not show this section.

Below the cards, the page draws the energy flow per device and a power chart
from the local history with a device choice, and, when a device reports its
cell voltages, a cell voltage chart of one pack from the same history. See
[Device cards](user/dashboard/devices.md).

![Devices page demo screenshot with the grid meter card first, then two inverter cards, the energy flow per device and the power chart](assets/preview-devices.jpg)

## Consumers Page

A consumer is an `external_mqtt` device of the `ems_consumer` family (see
[External Devices over MQTT](technical/configuration.md#external-devices-over-mqtt-external_mqtt)):
a meter that says what one appliance draws. It is part of the house load the
grid meter already measured, so it joins no device total, no validity flag and
no control decision, and it is not a device card. The live snapshot carries:

| Field | Meaning |
| --- | --- |
| `consumers` | `{history key: {"name": str, "online": bool, "power_w": number or null}}`; `null` while the consumer does not read |
| `consumer_total_w` | The sum of the consumers that read |
| `home_other_w` | `home_load_w` minus `consumer_total_w`, never below 0: the home use no consumer measured |

The store integrates each consumer per day like the channels below, under the
same per-sample gate, and prices it by `ems.energy_channels.home_grid_share`:
the share of the house load the grid supplied in that sample (import beyond the
house load charged a battery and is not the house's). That part of the
consumer's energy costs `price_per_kwh`, the rest counts as saved at the same
price. Every period of `/api/energy-stats` except `best_day` carries
`consumers: {history key: {name, last_date, kwh, grid_kwh, own_kwh, cost, saved}}`,
and so does each month of `monthly_current_year` and each year of `yearly`;
`consumer_peak_day` is `{date, consumers}`, the day the consumers drew most
together.

Everything a consumer records hangs on its **history key**: its `history_id`,
else its `mqtt.device_id` (`ems.zendure_mqtt.config_entries.consumer_history_keys`;
should a hand-edited config give two enabled consumers one key, the second
records under `<key>@<broker>`).
A rename or a move to another broker keeps the key, so its energy, cost and
power history follow it; `name` is what it is called now, or, for one that is
gone, what it was last called, with `last_date` the last day it drew. Admin's
maintenance preview asks before a change joins or parts a recorded history
(`admin/consumer_history.py`) and writes the answer as `history_id`.

The **Consumers** page ranks them live, by power or by name, stacks the five
that drew most over the last seven days as `consumer:<key>` series on the rest of the house (`home`
less them, see
[`/api/history/series`](#apihistoryseries--operational-history-sqlite)), and
prices them per period. The Overview's flow draws a line from **Home use** to
one **Consumers** block in **System**, and per device to the two consumers
drawing most and to **Other**, the rest of the house. The **Energy** page
repeats the period table, and **Analytics** has a **Consumers** view of the five
that drew most and the rest. See [Consumers](user/dashboard/consumers.md).

## Analytics Page

The **Analytics** page is the home for long-term, InfluxDB-backed analysis: one
large chart with views, a device choice, overlays, ranges up to 365 days, custom
date ranges, [zooming](#zooming-a-chart) and KPI cards. It is optional — when
InfluxDB is not configured the page shows a clean "InfluxDB analytics is not
configured" state, and the power charts on Overview and Devices (SQLite) keep
working unchanged. See
[Two history sources](#two-history-sources-sqlite-operational-vs-influxdb-analytics)
for the SQLite vs InfluxDB split and the endpoints involved.

![Analytics page demo screenshot with the Grid view: grid, home and AC charging over 24 hours and the grid KPIs](assets/preview-analytics.jpg)

## Forecast Page

The **Forecast** page shows what today, tomorrow and the week will bring: PV
with its range, consumption, when the batteries are full and how likely, the
day level, where the energy goes per hour, the weather, the forecast's
accuracy, the map of the sky the PV model learned, and the past year's unused
sun with a battery calculator. It needs the forecast
switched on (and with it InfluxDB); otherwise it says where to switch it on.
The Overview shows today and tomorrow in one line while the forecast runs. See
the [user guide](user/dashboard/forecast.md) and the
[internals](technical/forecast.md).

Endpoints:

```text
GET /api/forecast                       the status file: {enabled, placed, status}
GET /api/forecast/series?view=today     today's measured PV, load and charge, and the forecasts issued for today
GET /api/forecast/series?view=weather&range=24h|48h|7d
GET /api/forecast/series?view=accuracy&range=7d|30d|90d|365d   each scored day with its learned share, the ranges (a PV one also for learned and learning days) and learned_day_share
GET /api/forecast/series?view=plant&device=<name>&input=total|solar1..4   the learned map, the sun's paths, the inputs, and learning: the year's fields learned by sky and month, and finish
GET /api/forecast/series?view=unused     the past year's unused sun by month and the calculator's defaults
GET /api/forecast/series?view=efficiency&range=30d|90d|365d
GET /api/forecast/calculator?scenario=pack|device&capacity_kwh=…   one more battery replayed over the past year
```

## Zooming A Chart

Every chart with a time axis — the Analytics chart and the power charts on
Overview and Devices — is zoomed the same four ways:

- **Drag** across the plot. The selection is drawn while the pointer is down.
- **Mouse wheel** over the plot. It zooms around the pointer, so whatever is
  under it stays under it, and it never scrolls the page while the pointer is
  over a chart. One notch is one zoom step; a touchpad's scroll or pinch zooms
  by as much as the fingers move, as far as the browser lets the two be told
  apart.
- **Two fingers** on a touch screen. Pinching zooms around the point between
  them; moving them together moves the window too. One finger moving up or
  down still scrolls the page.
- The **Zoom in** and **Zoom out** buttons beside the chart's legend. They zoom
  around the middle of the visible window.

A zoomed chart — on Analytics any chart, zoomed or not — moves along the time
axis without changing its zoom: by scrolling sideways over the plot (a touchpad
swipe, or `Shift` with the mouse wheel), by swiping it sideways with one finger,
or with the **Earlier** and **Later** buttons beside **Zoom in**, which move it
by a quarter of its width and are greyed out where it can go no further: the
start and the end of the range, on Analytics the oldest data and the range's end.

**Reset zoom** appears as soon as a chart is zoomed and returns it to the whole
range. `Esc` does the same, and so does zooming all the way back out with the
wheel, a pinch or **Zoom out** — on Analytics zooming out of a window inside
the range with the wheel or **Zoom out** reaches the range, and zooming out
further, or a pinch, widens the window beyond it. Choosing another range, device or view also leaves the
zoom, and so does a click on the range or view already shown. A
zoomed chart keeps its zoom while new data arrives. A zoom never narrows below
a minute. The **Power today** chart on the Overview zooms within today.

What the charts do with a zoom is the difference between them:

- **Analytics (InfluxDB)** asks the backend for the visible window, which is how
  it gets the finer bucket and aggregation window for it — see
  [the query profiles](#two-history-sources-sqlite-operational-vs-influxdb-analytics).
  Its range sets only the window's width: whether zoomed or not, the window
  moves back with a swipe, a sideways scroll or **Earlier** and **Later** as far
  as the oldest point InfluxDB holds (`meta.earliest` of the series answer) and
  forward to the range's end, or to now from a range of its own, and each
  stretch it reaches is read in the bucket its length and age call for. Moved
  back onto the range, it is the range again, as after **Reset zoom**. A
  stretch without data keeps the chart's axes and buttons, with a note over
  the plot, so the window moves on from there; a window moved off the range's
  end names its day in the legend and its dates and times on the cards, and
  zooming out once the window holds all the history asks for nothing again.
  The page stops refreshing while it is zoomed or moved. A window the backend
  cannot answer says so, with **Reset zoom** on the page.
- **The power charts (SQLite)** do not ask again. There is a single profile, so
  their zoom only rescales the axis of the data already loaded.

## Energy Page

The **Energy** page shows historical inverter output totals and savings
estimates from the local SQLite aggregates: **Today**, **Yesterday**, **Last 7
days**, **Last 4 weeks**, **Last 12 months** and **Best day**, a strip with the
currency, the months with data, the years, the best day and the lifetime, every
month of the year as a bar (click one for its figures; **Table** lists all
twelve), and each year with the lifetime total.

A **Basic / Expert** switch at the top decides how many rows each card carries;
it is a per-browser display choice (`ems-modern.energyDetail` in
`localStorage`), not configuration, and it changes nothing on the server.

- **Basic** shows energy and savings, and self-sufficiency, solar and home use
  where they were measured.
- **Expert** adds AC charging, grid import/export and battery
  charged/discharged to the same cards — periods, months, years and the
  lifetime total alike — together with the output peak and the date the energy
  flows started being measured.

A value whose period was only partly measured carries a `◦`; a period the
channels never covered says "not measured" in Expert instead of listing zeros,
and Basic leaves its channel rows out.

In Expert, where a period contains AC-charged energy, the card carries an
extra **AC charging** figure. It has no monetary value attached on purpose: the
savings figure prices avoided import, and energy put into a battery has avoided
nothing yet — the discharge that does is already counted. Installations that
never AC-charge never see the row. See
[Energy and analytics](user/dashboard/energy.md).

![Energy page demo screenshot with the six period cards, the context strip, the months as bars and as a table, and the years and lifetime](assets/preview-energy.jpg)

## Schedule Page

The **Schedule** page sets the runtime values the Control page's runtime
settings change, at set times: rules with one switch point or a window, their
repeats, and every switch point of the next seven days. It needs a signed-in
session, and the EMS checks every rule before it can be saved. See
[Runtime settings and schedules](user/dashboard/runtime-settings.md#schedules)
and [Schedules](scheduler.md).

## Diagnose Page

The **Diagnose** page runs the read-only `emsctl diagnose` profiles
(**Installation**, **Deep**, **Hardware**, **Control**, **Control quality**)
from the browser and renders the versioned report contract (status, counts,
root causes, sections). **Copy JSON** copies the report, and **Support bundle**
downloads a redacted support bundle as a ZIP.

![Diagnose page demo screenshot with a Hardware report for an offline device: one error and two warnings, the root causes and the sections](assets/preview-diagnose.jpg)

This page is **operator-only**: it requires a configured dashboard password and
an authenticated session. With no password configured it says that none is
set; signed out it asks for a sign-in. Runs are snapshot-only (no
`--sample-seconds` sleeping over HTTP), single-flighted so they cannot be
hammered, and the served report is passed through secret redaction as
defense-in-depth.

## Logs Page

The **Logs** page tails the EMS service log from an in-memory ring buffer (the
stock service writes no log file). It polls incrementally, has a display level
filter (**All**, **DEBUG**, **INFO**, **WARNING**, **ERROR**), a **Follow**
switch, and **Clear**, which empties the view only. A separate **Service level**
choice changes the running service's log verbosity live (switch to `DEBUG` to
surface debug lines that are otherwise not emitted); the level filter only hides
what is already in the buffer, so raising the service level is what actually
produces more lines. The service level is a write action (session + CSRF); a
change the EMS refuses says why, and the choice goes back to the level the
service runs at. Like
Diagnose the page is **operator-only**. Lines are control-character sanitized
server-side and rendered as text in the browser; an optional redaction setting
(`diagnostics.log_redaction`) masks secret-looking values for shared/remote
deployments (raw by default for authenticated operators).

![Logs page demo screenshot with the level filter, Follow, the service level and the log lines, among them an error and a warning about an offline device](assets/preview-logs.jpg)

## Maintenance Page

The **Maintenance** page exposes the operator maintenance tools (backup, restore
and config upgrade) so a Docker-first user never has to drop to a terminal. It
has five cards: **Maintenance status**, **Safety notes**, **Backups**,
**Restore** and **Config upgrade**.

It is **operator-only** behind an authenticated session. The read endpoints
(`status`, `backups`, `config-upgrade`) require a valid session; every
create/inspect/restore/apply action is a write action (session + CSRF token).
Action buttons are disabled while a maintenance action is running, and a
server-side single-flight lock prevents concurrent backup/restore/upgrade
operations.

What it can do:

- **Create backups** (`config`, `databases`, and bundled `influxdb`) while the
  EMS keeps running. The page creates **unencrypted** local archives; it warns
  that backups may contain secrets and private energy data and should be stored
  safely. Bundled InfluxDB uses the same runner as the CLI; if InfluxDB is
  disabled or external, the status card says so instead of failing.
- **List and inspect backups** from the project backup directory only
  (`ems-*.tar.gz` / `.enc`). Inspect is a `POST` so an encrypted backup's
  password can travel in the body, never the URL. **Details** does not request
  a password, so encrypted contents stay locked there; use the restore preview
  or `emsctl` inspect with the password instead. Manifest summaries are
  sanitized (no file checksums).
- **Restore** config, local SQLite databases and bundled InfluxDB backups with
  a deliberate two-step flow: **select a backup → Preview restore (dry-run) →
  Confirm restore**. Restore wraps the same `ems.backup` core as
  `emsctl.py backup restore`. Every restore creates a rollback backup first (and
  refuses to start if the rollback fails), validates checksums, and uses
  non-interactive replace semantics only after explicit confirmation. Config
  restore reports that a restart and re-login may be required; database restore
  is coordinated with the dashboard store so SQLite files are not swapped
  mid-write; bundled InfluxDB restore is replace-style and external InfluxDB is
  rejected.
- **Preview and apply a config upgrade**. **Check config** shows the concrete
  added keys, migrated values, old defaults moved to today's, new explanatory
  comments, refreshable comments,
  and format/layout changes. Sensitive values are redacted. **Apply with
  backup** requires explicit confirmation, always creates a config backup first,
  and reminds the operator to restart the EMS.

Encrypted-backup passwords are read from the input only at request time,
travel in the request body, and are cleared from the field once a restore has
run; they are never written to browser storage.

![Maintenance page demo screenshot with the status, the safety notes, the backups, the restore form and a checked config upgrade](assets/preview-maintenance.jpg)

What it intentionally does **not** do: EMS version downgrade, image switching,
or container start/stop/restart. Downgrade is modelled as restore from a backup
that records the previous EMS version, not as picking an older image — use the
CLI for controlled offline operations. The canonical restore command remains
`python3 emsctl.py backup restore <archive>`.

## Local Preview (No Hardware)

For local UI development you can run the dashboard with deterministic, synthetic,
non-secret data — no hardware, MQTT, cloud access, SQLite history, passwords, or
running EMS loop required:

```bash
python3 scripts/serve_dashboard_preview.py
python3 scripts/serve_dashboard_preview.py --scenario firmware-status
python3 scripts/serve_dashboard_preview.py --scenario ac-charging
python3 scripts/serve_dashboard_preview.py --scenario write-mode
python3 scripts/serve_dashboard_preview.py --now 2026-10-21T18:30:00+02:00
```

It serves the real dashboard assets on `http://127.0.0.1:8767`, the dashboard
at `/`.
Scenarios cover a healthy system, a fleet where one device AC-charges the
surplus of another (`ac-charging`), mixed firmware-status values (including
unknown values), an offline device, and read-only/write-mode authentication
states; `--now` pins the preview's clock to one instant. The documentation
screenshots are captured against this server; see
[developer.md](developer/developer.md#local-dashboard-preview) for details.

## Configuration

The dashboard section in `config.json` controls startup:

```json
{
  "dashboard": {
    "enabled": true,
    "host": "0.0.0.0",
    "port": 8080,
    "database_path": "data/ems_dashboard.sqlite",
    "history_hours": 48,
    "write_interval_seconds": 5,
    "auth_file": "config/dashboard-auth.json",
    "ssl_enabled": false,
    "ssl_cert_file": "config/dashboard.crt",
    "ssl_key_file": "config/dashboard.key",
    "ssl_auto_generate": true,
    "session_idle_timeout_seconds": 1800,
    "session_absolute_max_seconds": 43200
  },
  "diagnostics": {
    "log_buffer_lines": 5000,
    "log_redaction": false
  },
  "energy_savings": {
    "enabled": true,
    "price_per_kwh": 0.0,
    "currency": "EUR",
    "max_sample_delta_seconds": 20,
    "timezone": "Europe/Berlin"
  }
}
```

`remember_open_sections` (`false` by default; **Remember open sections** in the
Admin console's **Dashboard** feature) lets each browser keep the sections of
the device cards it opened, such as **More values**, open on its next visit;
see [Device cards](user/dashboard/devices.md#4--the-folded-sections).

`database_path` is relative to the project directory unless an absolute path is
used. The SQLite database stores short-term live dashboard snapshots and
telemetry. Those short-term rows are cleaned according to
`dashboard.history_hours`. `write_interval_seconds` keeps SQLite database writes
low even when the EMS loop runs with a short interval. It applies **only** to the
SQLite dashboard history; the optional InfluxDB raw writer is independent and
writes every EMS loop (see the InfluxDB ingestion section below).

Daily energy statistics are stored in `daily_energy_stats` in the same database.
They are persistent daily aggregates and are not removed by the short-term
snapshot/telemetry cleanup. `energy_channel_coverage` records the first and
last day each channel was measured, so a period from before a channel existed
reads as unknown rather than as zero.

The stored snapshot rows do **not** carry `energy_stats`: the rollup is derived
from the daily table and attached by `/api/live`, `/api/events` and
`/api/energy-stats` instead, which keeps a 2 KB aggregate out of each row
written per dashboard write interval.

Energy statistics integrate measured inverter AC output over real elapsed time.
Intervals above `energy_savings.max_sample_delta_seconds` are skipped and the
integration baseline is advanced. This avoids false energy jumps after
restarts, downtime, or longer outages.

`energy_savings.timezone` defines the calendar timezone used for daily
statistics and period lookups such as Today and Yesterday.

## Dashboard Write Mode

Write mode is optional and only changes allowlisted runtime-state values: in
the **Runtime settings** card of the Control page, and as switch points on the
Schedule page. Every live value on the other pages stays read-only.

Dashboard write mode can change live EMS behavior. Enable it only on trusted
networks and only for operators who should be able to change runtime settings.

Enable write mode by setting a local dashboard password. If you installed with
the **Admin Console**, this password already exists — it is the shared EMS/Admin
password created on first start, stored in the same `config/dashboard-auth.json`.
The `emsctl.py` command is the CLI alternative (and how you set it on a
non-Admin install):

```bash
python3 emsctl.py dashboard set-password
```

Change the password:

```bash
python3 emsctl.py dashboard change-password
```

Disable dashboard authentication and write mode. This deletes the shared
Dashboard/Admin password; until a new one is set, the Admin Console lets the
next visitor choose it. The command asks for confirmation:

```bash
python3 emsctl.py dashboard disable-auth
```

Check status:

```bash
python3 emsctl.py dashboard auth-status
```

The password file stores PBKDF2-SHA256 hash metadata only. Missing
`config/dashboard-auth.json` means authentication is not configured and write
mode is unavailable.

Authenticated writes require the dashboard session cookie and a per-session
CSRF token. The backend validates every writable field with explicit allowlists.
Power limits are checked against the configured EMS and device limits, not only
generic type ranges. The routes follow the same allowlist, so a section is
reachable exactly when it is writable — there is no second list to keep in sync.

After a save the Control page reloads the runtime state, and it reads it again
every 30 s. The newest read wins: an answer to an earlier read -- the 30-s
refresh, a retry -- that arrives after a later one is dropped, data or failure
alike, so it never replaces the saved values with older ones. A save sends only
the fields that were changed; a field nobody edited takes a newer stored value.

What the Control page can change: EMS enabled / max total power / min output
limit / loop interval; per device its enabled flag, **AC charging**, **AC
discharging**, max power, PV priority, off-grid socket mode, AC role and AC
charge power, and the light, fan, buzzer and battery heating where the inverter
has them; Winter mode; and **AC charging** for the whole installation.

Both AC-charging switches take effect on the next control cycle. Turning either
one off stops a running charge in the same cycle, without a restart — stopping a
device that is drawing from the grid is the one action that must never wait.

## Security Hardening

The dashboard applies several local hardening measures:

- JSON API request bodies are capped at 16 KiB.
- Authenticated write requests require a server-side session and CSRF token.
- Login attempts are rate-limited in memory and old entries are pruned.
- Runtime-state updates are locked in-process before saving atomically.
- Browser responses include `no-store` caching, CSP, frame blocking, referrer
  restrictions, and common feature-denial headers.
- Server-Sent Events are limited globally and per client address, with a
  maximum connection lifetime.

These controls reduce accidental exposure and local abuse, but they are not a
substitute for a real internet-facing access layer.

## Optional HTTPS

The built-in dashboard can serve HTTPS directly for LAN usage:

```json
{
  "dashboard": {
    "ssl_enabled": true
  }
}
```

When HTTPS is enabled and the configured certificate/key are missing, EMS
auto-generates a self-signed certificate if `ssl_auto_generate=true`. Browsers
will show a warning for self-signed certificates; this is expected unless you
install or replace the certificate with one trusted by your clients.

Direct HTTPS is intended for local LAN access. Public internet exposure should
be handled with a VPN, reverse proxy, strong TLS, and external access control.
Do not expose the built-in dashboard directly to the public internet.

## API

The same API is reached through the console at `http://<host>:8090/api/...`.

Live snapshot:

```text
GET /api/live
```

The live snapshot includes `energy_stats` with:

```text
energy_stats.enabled
energy_stats.currency
energy_stats.price_per_kwh
energy_stats.channel_meta
energy_stats.today
energy_stats.yesterday
energy_stats.last_7_days
energy_stats.last_4_weeks
energy_stats.last_12_months
energy_stats.best_day
energy_stats.monthly_current_year
energy_stats.yearly
energy_stats.lifetime
energy_stats.lifetime.since_date
```

`lifetime.since_date` is the first date in `daily_energy_stats` with
`sample_count > 0`. It is day-accurate and uses the stored local statistics
date, not the current runtime timestamp.

### Energy channels

Every period, month and year entry carries the measured channels beside the
inverter output:

```text
<entry>.channels.<channel>.wh
<entry>.channels.<channel>.kwh
<entry>.coverage.<channel>     only when it is not "full"
<entry>.grid_to_battery_wh
<entry>.grid_to_battery_kwh
<entry>.ratios.self_sufficiency
```

The channels are `grid_import`, `grid_export`, `battery_charge`,
`battery_discharge`, `pv_yield` and `home_consumption`. They are the two
directions of the snapshot's signed grid and battery power plus PV and house
load; `ems/energy_channels.py` owns that split and is the only place that
states the sign convention.

`home_consumption` is what the household draws: `inverter output + grid power`
less the power the fleet charges from AC — winter mode, full-charge assist, an
`ac_input` device — because the grid meter alone cannot tell a charging device
from a household load (`ems.power_direction.derive_house_load_w`). Days that
EMS v0.8.11 and v0.8.12 recorded still count that charging in home use.

Whether a sample may be integrated is decided for the sample as a whole:
`grid_power_valid` and `device_power_valid` both have to hold, or the sample
counts for no channel and writes no daily row at all. `device_power_valid` is
false once an **enabled** device's telemetry is older than
`system.output_control.telemetry_max_age_seconds` — the window the control loop
itself keeps *calculating* inside, so a single failed read is not a hole — or when
that device has never answered at all. (The loop stops *writing* to a silent
device after a single failed read; that is a different question, because a command
is not a measurement.) A device disabled in the runtime state
does not hold the statistics — and pays for that exemption by dropping out of
the aggregate totals while its telemetry is stale, so a unit switched off for the
season cannot have its last reading integrated until the EMS restarts. An
**enabled** device that went quiet stays in the totals instead, because its whole
sample is dropped anyway and the Overview should keep showing what the control
loop still calculates with. A telemetry-only MQTT device is judged by its own
`stale_after_seconds`. A per-channel gate would let the two sides of the ratio
be measured over different samples — house load rests on the meter *and* the
devices, grid import on the meter alone — which turned a 50 % day into 25 %.
The price is that a valid meter reading taken while a device was away is
dropped with the rest of its sample; that keeps every channel on one basis and
makes the hole visible in all of them.

`energy_savings.max_sample_delta_seconds` has to **exceed**
`dashboard.write_interval_seconds`, or the interval between two stored samples
reaches the window the statistics accept and little or nothing is integrated —
at equality, loop jitter decides each sample. `emsctl diagnose` reports that
pair as `energy_sample_window_below_write_interval`.

`system.output_control.telemetry_max_age_seconds` is the second setting that can
silence the statistics, because it decides whether a device reading counts as
measured. `emsctl diagnose` reports `energy_telemetry_window_disabled` when it is
not positive (the control loop reads that as "always stale", so nothing is ever
integrated) and `energy_telemetry_window_below_loop_interval` when it is shorter
than one loop interval, where a single missed read already ages out before the
next one arrives, and `energy_telemetry_window_far_above_loop_interval` when it is
far above the loop interval (12 intervals, or 60 seconds, whichever is more
generous), where the opposite happens: a device that has gone quiet keeps
contributing its last reading for that long, so the statistics count energy it
did not deliver.


`coverage` reports only the channels that did **not** measure the whole entry:
a channel missing from the map measured all of it. The states are `partial`
(the channel started or stopped inside the range, or a day inside it has a
hole) and `none` (the range lies entirely outside what the channel measured).

A day is recorded as holed in `energy_channel_gap` when a sample could not be
read — an unreachable grid meter, a device whose telemetry aged out — and when an
interval was skipped because too much time had passed: a restart or an outage
marks the day the samples stopped and the day they came back. Whole days in
between carry no row at all, and a range that contains one is incomplete by its
day count.

The very first sample of all is the **start** of the measurement rather than a
hole in it, even though the channel began somewhere inside that day. Marking it
would leave every range that contains the start — the lifetime, the first
month, the first calendar year — incomplete for good, and those are the ranges
whose ratio a reader keeps. The price is one partly measured day inside them;
`channel_meta[].since` and the board's `Energy flows since` row say when the
measuring began.

Both `coverage` and `lifetime.since_date` are built from the sample timestamps,
so a system whose clock was wrong before it reached NTP can backdate them by
the length of that error.

`self_sufficiency` is the share of house consumption the house did not draw
from the grid; energy a battery gives it counts as its own. It is derived at
read time from `home_consumption`, `grid_import` and `grid_to_battery_wh`, and
is `null` unless the two channels were being measured across the whole entry —
from a first day at or before its start to a last day at or after its end.

Grid energy a battery charges is not house consumption, so the ratio takes
`grid_to_battery_wh` out of the import. `home_consumption` has the power the
fleet charges from AC netted out already, so the grid energy that went beyond
it can only have gone into a charging battery; it is integrated sample by
sample (`ems.energy_channels.grid_to_battery_wh`) and shares the coverage of
`grid_import`: where that is `partial` or `none`, so is this figure. Whether
the rest of the import fed the house or a battery the meter cannot tell — one
device may be charging from another's output — and it is counted as the
house's, so no import the measured home use accounts for is booked to a
battery. What a battery later gives the house counts as its own, whatever
charged it: the EMS does not trace grid energy through a battery, so a battery
that charged from the grid and discharged into the house lifts the ratio above
the solar share. A day recorded before `grid_to_battery_wh` existed has 0 there
and counts its whole import, as it always did.

Time inside the entry that nobody measured — a hole in a day, a day the EMS
never ran — marks the figures instead of hiding the number. A sample is
integrated for every channel or for none, so both sides of the division lose
exactly the same samples, and what is left is the ratio of the measured part.
The price is that after an outage the figure describes the part of the period
that was measured, and carries the mark; the alternative is that no
installation ever reads a ratio for a month, a year or its lifetime, because
every one of them restarts eventually.

`channel_meta` lists each channel once with `id`, `label`, `unit` and the
`since` / `until` dates it has been measured, so a client renders the channels
from the payload instead of keeping its own copy of the list.

Energy statistics only:

```text
GET /api/energy-stats
```

### Two history sources: SQLite (operational) vs InfluxDB (analytics)

The dashboard deliberately keeps two **independent** time-series sources so the
operational views stay fast and dependency-free while long-term analysis lives
in its own workspace:

| Source       | Backed by                         | Drives                                 | Endpoint               |
|--------------|-----------------------------------|----------------------------------------|------------------------|
| **SQLite**   | local snapshot store (always on)  | the power charts and today tiles on Overview, the power chart on Devices | `/api/history/series`  |
| **InfluxDB** | optional InfluxDB 2.x (opt-in)    | the dedicated **Analytics** page       | `/api/analytics/series`|

InfluxDB never silently replaces the SQLite history: `/api/history/series` is
**always** SQLite-backed, so the Overview and Devices pages work with zero
external dependencies and remain the default experience. Enabling InfluxDB only
adds the Analytics page's data; it does not change the operational charts.

#### How analytics data gets into InfluxDB (ingestion)

The recommended, out-of-the-box setup needs **no separate collector process**:

```text
config.json (influxdb.enabled = true)
docker compose up -d        # InfluxDB
# Analytics works
```

When `influxdb.enabled` is true and the EMS is reading real hardware (not
simulation/replay), the control loop writes the telemetry it already collects
each cycle directly into the `{prefix}_raw` bucket via the native writer
(`ems/history/influx_writer.py`). There is **one** telemetry collection per
cycle, fanned out to multiple storage targets:

```text
Telemetry snapshot ── runtime state
                   ├─ SQLite history
                   ├─ dashboard data
                   └─ InfluxDB writer ─> {prefix}_raw ─> 1m ─> 5m ─> 1h
```

The native writer is **non-blocking and failure-isolated**: it only enqueues
line protocol onto a bounded queue that a background daemon thread drains, so a
slow, offline or misconfigured InfluxDB never blocks or stops the control loop;
errors are logged as rate-limited warnings and the writer reconnects
automatically. It writes only to the raw bucket — the downsampling tasks
reconciled by `emsctl.py influx sync` handle raw -> 1m -> 5m -> 1h. The hardware
is never polled a second time.

**Write cadence — InfluxDB raw vs SQLite history are decoupled:**

```text
InfluxDB raw write cadence  = EMS loop cadence (system.loop_interval)
SQLite dashboard history    = dashboard.write_interval_seconds
```

The native writer enqueues one raw sample **every EMS control loop**, so the raw
bucket represents the highest available EMS sampling resolution (with a 5s loop,
~5s resolution). The SQLite dashboard history keeps its own, typically lower,
cadence from `dashboard.write_interval_seconds` and is unchanged — you do **not**
need to set `write_interval_seconds = 0` to get full-resolution InfluxDB data.

The raw cadence can optionally be throttled with
`influxdb.raw_write_interval_seconds`:

```text
0 or null = write one raw sample every EMS loop (default)
N > 0     = write at most one raw sample every N seconds
```

Both intervals are measured from the start of an EMS cycle, not from the moment
the sample is written, which moves with how long the device reads took. An
interval equal to `system.loop_interval` therefore keeps every cycle, and a
longer one waits for the first cycle that starts at least that long after the
last sample (a 7 s interval at a 5 s loop writes every 10 s).

Spike visibility is ultimately bounded by this sampling cadence:
**InfluxDB can only show spikes that were actually sampled by the EMS loop.**
A spike shorter than the EMS loop interval can still be missed if it occurs
between two samples.

**Advanced usage — the standalone collector.** The collector
(`scripts/capture_runtime_to_influx.py`, see
[develop-tool-influxdb-telemetry.md](developer/design-notes/develop-tool-influxdb-telemetry.md)) is no
longer required for normal operation. It remains available for development,
diagnostics, experiments and backfill. It writes the same device and Shelly
meter schema as the native writer (`zendure_device` / `shelly_meter`, numeric
fields as float), but it cannot write `ems_runtime.target_output` because it does
not run the EMS controller — so the EMS Target series stays empty for
collector-captured data.

#### `/api/history/series` — operational history (SQLite)

```text
GET /api/history/series?range=24h&series=pv,output,battery&devices=WR1
GET /api/history/series?start=1717200000&end=1717286400&series=pv
```

Supported ranges are `1h`, `6h`, `24h`, `7d`, `30d`, `365d`. `series` and
`devices` are optional comma-separated lists; an empty/invalid `series` falls
back to the default `pv,output,battery`. A range holding more than 2,000
snapshots is thinned to an even subset of at most 2,000, and `meta.stride`
names the step. Besides the catalog series
(`ems/history/provider.py`, including `consumers` and `home_other`),
`consumer:<key>` reads one consumer's power by its history key, up to 32 of
them in a request; the key is percent-encoded (`consumer:plug%40Dryer`), because
the list is split on commas, and at most 256 characters long. InfluxDB answers the same
ids from its `consumer` measurement (tag `device`, the history key; field `power`) and the
meter's `house_other` field. `cell_min:<pack>` and `cell_max:<pack>` read one
battery pack's lowest and highest cell voltage in volts, the packs numbered
from 1 to 16 as `devices.<name>.battery_packs` numbers them; with `devices`
they read the selected devices, without it every device the EMS controls, and
across devices the lowest and the highest one count; a device offline or out of
date at the time counts none. InfluxDB answers them from its `battery_pack` measurement (tags `device`
and `pack`; fields `cell_min_v` and `cell_max_v`), keeping each window's lowest
and highest value rather than its mean, so a short dip still shows in a long
range. SQLite reads them from the snapshot's `battery_packs` and thins a long
range to at most 2,000 snapshots like every other series, so it can miss a dip
shorter than the gap between two of them. `pack_temp:<pack>` reads one pack's
temperature in °C the same way, the mean across devices, `pack_soc:<pack>`
its own state of charge in percent, `pack_voltage:<pack>` its voltage,
`pack_current:<pack>` its current and `pack_power:<pack>` its power, the last
two positive while it charges (`flow_w`, `current_a`), and `cell_spread:<pack>`
the gap between its highest and lowest cell of one reading, each window's and
each thinned stretch's widest. With `devices`,
`device_temp`, `device_voltage` (the device's battery voltage), `min_soc`, `winter_target`, `heat_state`, `low_temp`,
`error_flag`, `derate`, `winter_hold`, `ac_input`, `charge_avail`,
`discharge_avail` and `input_limit` read the battery's condition (see [A
battery in the cold](technical/influxdb.md#a-battery-in-the-cold)); InfluxDB
answers them, a state with each window's maximum, which a thinned long range
keeps too; SQLite answers them empty. For a **custom range**, pass `start`
and `end` (epoch seconds or ISO 8601) instead of `range`; the response then
reports `"range": "custom"`. `start >= end` or unparseable bounds return
`400 invalid_range`. The response is columnar
(`time`, `series`, `devices`, `source`, `window`, `range`, `meta`) so the
front-end uPlot chart can plot every series on one shared time axis. The
`source` is always `sqlite`. When the range reaches further back than the store
keeps (`dashboard.history_hours`, 48 h by default — so `7d` and beyond),
`meta.retention_hours` names the retention, and the chart says under it that
the local history keeps that many hours and older data is in Analytics.

The power charts on the **Overview** and **Devices** pages use this endpoint.
**Power today** on the Overview plots solar, home, battery and grid from
midnight, with **1 h**, **6 h**, **Today**, **24 h** and **7 d**; it also feeds
the hourly today tiles and their comparison with yesterday. **Power, last 24 h**
on Devices plots solar, inverter output and battery with **1 h**, **6 h**,
**24 h** and **7 d** and a device choice. Both are intentionally minimal — no
overlays, views or KPIs — so these operational pages stay quick to load. They
[zoom](#zooming-a-chart), but only by rescaling the axis: there is one query
profile here, so a narrower window never re-queries.

#### `/api/analytics/series` and `/api/analytics/status` — analytics (InfluxDB)

```text
GET /api/analytics/status
GET /api/analytics/series?range=30d&series=pv,output,battery&devices=WR1
GET /api/analytics/series?start=1717200000&end=1717286400&series=pv
```

These are served exclusively by the InfluxDB `HistoryProvider` and are only
active when `influxdb.enabled` is set in config. `/api/analytics/status` returns
`{"available": <bool>, "provider": "influxdb", "reason": ...}` so the front-end
can render a clean state. When InfluxDB is **not** configured, both endpoints
respond with HTTP 200 and `{"available": false, "reason": "not_configured"}`
(never a broken chart or a JavaScript error); the Analytics page then shows an
"InfluxDB analytics is not configured" card. The series response shares the
same columnar shape as `/api/history/series`, with `source` set to `influxdb`;
its `meta` names the `bucket` read and `earliest`, the oldest point any planned
bucket holds in epoch seconds (looked up at most every ten minutes, `null` when
it cannot be read), as far back as Analytics moves its window.

A series id `<series>@<device>` reads that series of one device, the device
percent-encoded, so one request carries a line per device on one time axis,
for example `series=battery@Grill,battery@Terasse,heat_state@Grill`. Only the
analytics endpoint reads them, at most 96 per request; the local history drops
them. The device is resolved and checked like a `devices` name (a name no query
may carry answers `400 invalid_device`), and each series is answered under the
very id that asked for it. A series that is not per device, such as `home`,
answers nothing for one device. Two series exist for these lines:
`pack_temp_max`, a device's warmest pack, and `cell_low`, its lowest cell; a
long range keeps their extremes when it is thinned, as it keeps a state's.

A query whose bucket was never created answers the same way, with
`{"available": false, "reason": "schema_incomplete", "bucket": ..., "missing_buckets": [...]}`
and a hint that the EMS creates the bucket by itself, naming `emsctl influx sync --safe`
and the Admin console's Repair analytics to do it at once. The hint changes when no sync would
create that bucket — a `query_profiles` entry naming a bucket that no
`downsampling` entry produces — because there the config disagrees with itself
and the command would change nothing. Each range reads the bucket its query
profile names, so a partial schema leaves the short ranges working and empties
only the longer ones — see
[technical/influxdb.md](technical/influxdb.md#analytics-is-empty-although-influxdb-is-reachable).

The **Analytics** page is a dedicated, larger analysis workspace reusing the
energy colours of every other chart, with a range selector, a device choice,
custom date ranges, [zooming](#zooming-a-chart), overlays, views and KPI cards —
one combined chart, never a chart explosion.

The views keep the same single chart and only change the visible series and the
energy KPI cards (no extra chart pages):

- **Overview** — Solar, Output, Battery; KPIs Solar, Output,
  Battery charged, Battery discharged.
- **Grid** — Grid, Home use and AC charging, the AC charging dotted and
  unfilled in the grid's colour, as the part of the grid power the battery
  took; KPIs Grid import, Grid export, Home use, AC charging.
- **Solar** — Solar and Output; KPIs Solar, Solar peak, Output.
- **Battery** — the batteries, one measure at a time, for **All devices** or
  one. For all devices a measure draws one series per device, as
  `<series>@<device>` ids (the device percent-encoded) that one request carries
  and the analytics endpoint answers under the very id it was asked for:
  `battery@<device>` for Power (KPIs Battery charged and discharged from the
  plain `battery`, the request's sum), `soc@<device>` for State of charge,
  `pack_temp_max@<device>`, the device's warmest pack, for Temperature (KPI
  Warmest pack), `cell_low@<device>`, its lowest cell, for Cells (KPI Lowest
  cell), and in Expert `device_voltage@<device>` for Voltage; the states'
  lanes come once per device too (`heat_state@<device>`, …) and the only
  overlay is `soc`. Winter, Current and Limits show one device, the first
  when none is picked. For one device: every pack's `pack_power:<n>` with the
  device's `battery`, both drawn below zero while they charge (KPIs Battery
  charged, Battery discharged), every pack's
  `pack_temp:<n>` with the inverter's `device_temp` as a solid line (KPIs
  Coldest pack, Warmest pack), every pack's
  `pack_soc:<n>` on a 0–100 % axis (KPIs Emptiest pack, Fullest pack), one
  pack's
  `cell_min:<n>`/`cell_max:<n>` (KPIs Lowest cell, Highest cell, and Widest
  cell spread from the pack's `cell_spread:<n>`, which the request carries
  beside them), Winter, or, in Expert,
  every pack's `pack_voltage:<n>` with the device's `device_voltage` (KPIs
  Lowest and Highest pack voltage), every pack's `pack_current:<n>` drawn like
  its power on an amp axis through 0 A (KPIs Strongest discharge, Strongest
  charge), and
  `charge_avail`, `discharge_avail` and `input_limit`. Its overlays are
  `soc`, and in Expert `min_soc` and `winter_target`. Winter draws the
  device's `pv`, `ac_charge`, `battery` (below zero while it charges) and
  `output` in watts with `soc`, `min_soc` and `winter_target` on the percent
  axis and no overlays, and under it a second chart of every pack's
  `pack_temp:<n>` with `device_temp`; the two share the cursor and the zoom,
  and one request carries both. The same request carries the state lanes of the
  **States** card, open when the page opens: `heat_state`, with Winter or in Expert also `ac_input` and
  `winter_hold`, in Expert also `low_temp`, `derate` and `error_flag`. The
  lanes take the window, the plot's edges, the grid and the time labels from
  either chart after every redraw (`TimeChart`'s `onframe`), so a zoom moves
  them with it, and mark the moment under either chart's cursor (`oncursor`);
  while neither chart has anything to draw, they span the loaded data. Basic or Expert is kept in
  `localStorage` (`ems-modern.analyticsDetail`). See
  [Battery](user/dashboard/energy.md#battery).

The chart's time axis spans the chosen range, as the response's `start` and
`end` name it, up to now at most, whatever the data covers; a stretch at its
start or end without a point, longer than a gap, is hatched as one (a value
recorded only since an update, say). A zoomed chart spans its window. A
refresh draws into the same chart rather than building a new one.

Every view adds **Current state of charge** and **Runtime role**.

Energy KPIs are integrated from the window the chart loaded, and each of them
and Solar peak names that window: the range button (`Solar · 24 h`), or the
length of a custom range or a zoom (`Solar · 3 d`, `Battery charged · 20 min`).
Current state of charge and Runtime role come from the live snapshot. With a
device selected, Solar, Output, Battery charged, Battery discharged, AC
charging, Solar peak, Current state of charge and Runtime role describe that
device; Grid import, Grid export and Home use always describe the grid meter,
which measures the whole house. A device that reports no charge level shows `—`
for Current state of charge, not 0 %, and a read-only device (telemetry only, or
an external device) has no runtime role: it shows `—` on its own and is left
out of the role of all devices. A step between two samples longer than
three times the series' typical spacing is a gap in the record and is not
integrated, so an outage does not count as power held at its last value. A
KPI's series is always part of its view's fetched set — a KPI reading a series
the view does not request would render a permanent `—`, which reads like a
measurement rather than a wiring mistake.

Overlay toggles add optional series on top of the active view without changing
it: **EMS target**, **Grid**, **AC charging** and **State of charge** (drawn on
its own 0–100 % scale on the right). An overlay is drawn as a dashed line
without a fill, so it reads as laid over the view's own series;
a series the view carries itself, such as Grid on the Grid view, keeps its
style. Every overlay is data-backed (no overlay is
empty by design). The live legend above the chart reports every visible series
at the cursor. Every power chart — Analytics and the SQLite charts on Overview
and Devices — draws the battery below zero while
charging and above zero while discharging, and its legend reads *Charge* or
*Discharge* with the power. That is display only: the APIs, the stores and the
KPIs keep the battery positive while charging. A custom date range (**From** /
**To** + **Apply**) replaces the range buttons while it is set.

Analytics series definitions (consistent across the native writer, the InfluxDB
schema/provider and the frontend):

- **Grid Power** (`grid`) — meter exchange power measured by the Shelly / grid
  meter, positive = import from grid, negative = export to grid. Source:
  `shelly_meter.grid_power`.
- **Home Load** (`home`) — calculated household load (the Shelly / grid meter
  does not measure household load directly; it is derived from inverter output
  and grid power), `max(0, inverter_output_total - ac_charge_total +
  grid_power)`. The meter cannot tell a charging device from an appliance, so
  its draw is subtracted again or the household is billed for it. Stored as
  `shelly_meter.house_load`; derived once in `ems.power_direction`.
- **AC Charge** (`ac_charge`) — measured AC input power summed over the devices
  (`gridInputPower`), positive while charging and 0 otherwise. It is the
  measured value, not the commanded charge target. Source:
  `zendure_device.grid_input`.
- **EMS Target** (`target`) — the EMS effective output target actually used by
  the controller after limits and safety logic (`effective_target_total_w`).
  Source: `ems_runtime.target_output`.

Performance and refresh behavior:

- The endpoint decimates each response to at most ~2000 points per series, so
  long ranges stay fast (a 365d query over 100k+ raw snapshots returns in well
  under a second). Zoom/custom ranges request a narrower window and so return
  finer detail.
- The bucket and aggregation window are picked from `influxdb.query_profiles`
  by the **effective requested range** (`end - start`), not by the dashboard
  period button. The default profiles are:

  | requested range | bucket | aggregation window |
  | --------------- | ------ | ------------------ |
  | ≤ 1h            | `raw`  | `1s`               |
  | ≤ 6h            | `raw`  | `10s`              |
  | ≤ 24h           | `1m`   | `1m`               |
  | ≤ 30d           | `5m`   | `5m`               |
  | longer          | `1h`   | `1h`               |

  The `raw` bucket holds every stored snapshot; the **aggregation window** is a
  separate `aggregateWindow(every: …, fn: mean)` step that smooths the raw
  series before plotting. A short window (`1s` for ≤ 1h) keeps short power
  spikes visible instead of averaging them into a 10s mean. Because profile
  selection uses `end - start`, [zooming](#zooming-a-chart) into a sub-1h slice
  of a 24h / 7d / 30d view re-queries with the raw / `1s` detail profile, while
  a ~2h zoom uses the raw / `10s` profile. A window that starts longer ago
  than its profile's bucket keeps data (`influxdb.retention`) reads the next
  coarser profile whose bucket still keeps it: with the default 14 days of raw
  data, a one-hour zoom three weeks back reads `1m`, so it shows minutes
  rather than an empty chart. Profiles are user-configurable;
  custom `query_profiles` override these defaults.
- Spike visibility is ultimately bounded by the actual sampling/write interval,
  not by the chart window. With the EMS writing roughly every 3s, a 1h chart can
  show ~3s-level detail, but a spike shorter than the write interval can still be
  missed because it was never sampled.
- The Analytics page refreshes every 30 s, but only while it is on screen and
  the browser tab is visible, and not while its chart is
  [zoomed](#zooming-a-chart). Each view loads only its own series and the
  overlays switched on. An answer for a choice that is no longer on screen — a
  refresh overtaken by a device, range, view or zoom choice — is dropped, so the
  chart and KPIs show the latest choice. While a read runs, a *Loading* pill
  lies over the top of the chart, or of its empty frame, taking no room, so
  neither the chart nor the card's heading moves when it comes and goes; under
  a view that is unavailable or failed to load, it shows in a row kept free for
  it. A refresh that fails keeps the last answer and says *Could not refresh;
  this is the last answer.* under the chart; a new range
  whose read fails says so instead of showing the last range under the new
  label. The power charts on Overview and Devices refresh once a minute under
  the same rules.
- Every page lays out for a phone (controls and chips wrap, KPI cards reflow,
  charts get less height) and shows explicit loading, empty and unavailable
  states.

Browser-CPU behavior (live updates):

- Only the page on screen exists: switching pages builds the new one from the
  latest snapshot, and a page that is not shown renders nothing and fetches
  none of its own data.
- The charts are **reused in place** (`uPlot.setData`) across refreshes; a chart
  is only rebuilt when its structure changes — the series, the colour scheme,
  the language or its height. A rebuild keeps a zoom.
- `dashboard.animation_mode` (`normal` / `reduced` / `off`) slows (`reduced`,
  half speed) or stops (`off`) the energy flow's moving dashes to lower CPU/GPU
  load; `prefers-reduced-motion` and the **Motion** choice in the Appearance
  menu are honored on top of it. See
  [configuration.md](technical/configuration.md).

End-to-end tests (`tests/test_history_analytics_e2e.py`) cover the whole path.
The SQLite variant always runs (records snapshots through the real
`DashboardStore`, serves the real dashboard, and asserts the
`/api/history/series` payload). The InfluxDB variant is opt-in and runs against a
live InfluxDB 2.x when these are set (e.g. with the bundled Docker InfluxDB from
`develop/influxdb/`), asserting the `/api/analytics/series` payload:

```bash
EMS_INFLUX_E2E_URL=http://localhost:8086 \
EMS_INFLUX_E2E_TOKEN=<token> \
EMS_INFLUX_E2E_ORG=ems-e2e \
pytest tests/test_history_analytics_e2e.py
```

It reconciles the schema, writes telemetry line protocol, and reads it back
through the HTTP endpoint with InfluxDB as the active provider (test-scoped
`emse2e_*` buckets).

Live updates:

```text
GET /api/events
```

The event stream uses Server-Sent Events and emits `telemetry` events.

Auth and runtime APIs:

```text
GET  /api/auth/status
POST /api/auth/login
POST /api/auth/logout
POST /api/auth/refresh
GET  /api/runtime
PATCH /api/runtime/system
PATCH /api/runtime/winter
PATCH /api/runtime/ac_charge_control
PATCH /api/runtime/device/<name>
```

The `PATCH` endpoints and `POST /api/auth/refresh` require a valid login session
and `X-CSRF-Token`.

Operator-only diagnostics and logs (require an authenticated session; GET-only,
no CSRF since they are side-effect-free):

```text
GET /api/diagnose?profile=install|deep|hardware|control|control_quality
GET /api/diagnose/support-bundle
GET /api/logs?after=<seq>&limit=<n>&level=<min-level>
```

Changing the service's runtime log verbosity is a state change and uses the
write-auth path (session + `X-CSRF-Token`):

```text
POST /api/logs/level   body {"level": "DEBUG|INFO|WARNING|ERROR|CRITICAL"}
```

`/api/logs` returns `{lines, cursor, dropped}`; pass the returned `cursor` as the
next `after` for incremental polling. `dropped` is `true` when the ring buffer
rolled past the caller's cursor.

Operator-only maintenance (backup, restore, config upgrade). The `GET` read
endpoints require an authenticated session (no CSRF, side-effect-free); every
`POST` is a write action and requires session + `X-CSRF-Token` (inspect and
restore-plan are `POST` so an encrypted backup's password can travel in the body
instead of the URL):

```text
GET  /api/maintenance/status
GET  /api/maintenance/backups
GET  /api/maintenance/config-upgrade
POST /api/maintenance/backups/create         body {"type": "config|databases|influxdb"}
POST /api/maintenance/backups/inspect        body {"file": "...", "password": null}
POST /api/maintenance/backups/restore-plan   body {"file": "...", "password": null}
POST /api/maintenance/backups/restore        body {"file": "...", "password": null,
                                                   "confirm_preview": true,
                                                   "confirm_restore": true,
                                                   "confirm_replace": true}
POST /api/maintenance/config-upgrade/apply   body {
                                                   "plan_id": "<plan id from GET /api/maintenance/config-upgrade>",
                                                   "refresh_comments": true,
                                                   "confirm_apply": true
                                                 }
```

All file parameters are basenames and reject path traversal (`/`, `\`, `..`,
absolute paths, or names outside the backup directory). Encrypted backups
without a password are reported as `encrypted=true`/`manifest_available=false`.
`restore-plan` returns a dry-run action list and writes nothing; `restore`
creates a rollback backup first (refusing to start if that fails), then restores
with replace semantics and returns the rollback path plus restart/re-login
hints. `config-upgrade` redacts suspicious values. Its latest preview response
provides the `plan_id` required by `config-upgrade/apply`; apply fails when that
plan is stale or no longer matches the current config/template state. Refresh
the preview before trying again. Apply also requires `confirm_apply` and always
creates a config backup before writing.
Restore wraps the same `ems.backup` core as `emsctl.py backup restore`; EMS
version downgrade and container controls are intentionally not exposed — see
[Maintenance Page](#maintenance-page).

## Session Lifetime

A login session's idle timeout slides on genuine user interaction (a throttled
`POST /api/auth/refresh` heartbeat; background polling does not count), bounded
by an absolute maximum lifetime measured from login. Closing the browser logs
out immediately (the session cookie has no `Max-Age`); walking away with the tab
open logs out within the idle timeout.

Both timeouts are configurable; `0` disables a bound (an explicit "infinite"
opt-in) and negative values are rejected back to the secure default:

- `dashboard.session_idle_timeout_seconds` — default `1800` (30 min)
- `dashboard.session_absolute_max_seconds` — default `43200` (12 h)

The secure defaults are 30 min / 12 h. Setting either to `0` weakens the
"walk away → logged out" property and the stolen-cookie bound; it is an explicit
per-deployment operator choice. With an Admin Console, its sign-in is the one
sign-in; it takes the two limits when it starts where they are shorter than its
own 30 min / 12 h, and it keeps its sessions across a restart, so an update
does not sign you out.

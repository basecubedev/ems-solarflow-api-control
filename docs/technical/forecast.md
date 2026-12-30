# Forecast internals

How the PV, load and battery forecast is made, where it keeps what it learns,
and what it sends where. The user's view is in
[Forecast](../user/dashboard/forecast.md).

## Boundaries

- **Display and publishing only.** Nothing in `ems/forecast/` writes to a
  device, decides a write or feeds the control loop; `ems/controller.py`,
  `ems/target_control.py`, `ems/ac_charge_control.py` and `ems/zendure/power_command.py`
  do not import it (`tests/test_forecast_cli.py` holds that).
- **Two threads, following its settings.** `ems/forecast/worker.py` runs
  beside the control loop while `forecast.enabled` holds, outside simulation
  and replay; `ems/forecast/service.py` checks the settings every five seconds
  on a thread of its own and starts the worker, stops it, or replaces it with
  one that runs the new settings, waiting for a worker still inside a tick to
  end first. Without InfluxDB switched on at the EMS's start the worker reads
  nothing and says `influx_unavailable`. It reads only InfluxDB and the
  configuration and writes only the `<prefix>_forecast` bucket, the status file
  and, when asked, MQTT. It learns and forecasts only the devices
  `config.json` names, so a renamed or removed device drops out at once. Every
  failure stays inside the thread, is logged once per reason and retried after
  a growing pause (1, 5, 15, 30, 60 minutes).
- **Settings** are operating values in the runtime state, the API key alone
  in `config.json` ([configuration](configuration.md#forecast)); a change takes
  effect within seconds. The forecast is switched on only while InfluxDB is
  (`SECTION_REQUIRES`).
- **Weather by place.** Every weather sample is stored with the place it was
  fetched for (`place`, both coordinates on the 0.02° grid), and only the
  current place's weather is read, counted as history or learned from; a model
  learned for another place is not taken. The morning's and the evening's
  captured forecasts name their place too: one made for another place is made
  again, and its score counts toward that place's ranges, never this one's.
  A corrected place fetches its own history and learns anew. The forecast
  computes with the place on that grid (`weather.on_grid`), so nothing it
  shows, stores or serves signed out gives back more of the place than
  Open-Meteo gets.

## Modules

| Module | Does |
| --- | --- |
| `sun.py` | Sun position (NOAA formulas, well under half a degree), sunrise and sunset, Haurwitz clear-sky irradiance, clear-sky index and sky class, the 10°/5° bins |
| `weather.py` | Open-Meteo client: forecast, satellite archive, place search; coordinates rounded to 0.02°; every sample keyed by the start of its interval |
| `pv_model.py` | Learning the per-input table and the forecast from it |
| `load_model.py` | The household load profile |
| `battery.py` | The batteries run through the EMS's rules |
| `scenarios.py` | The error model and the seeded runs |
| `assemble.py` | One forecast: steps, curves, day summaries, the snapshot (`SCHEMA_VERSION` 1) |
| `unused.py` | The past half-hours: held-back PV, grid energy, modelled days |
| `efficiency.py` | The devices' efficiencies from their five-minute windows |
| `calculator.py` | One more battery replayed over the past year |
| `store.py` | InfluxDB reads and writes |
| `worker.py` | The schedule |
| `publish.py` | MQTT |
| `cli.py` | `emsctl forecast` |

## Weather

| Use | Request | Step |
| --- | --- | --- |
| Forecast, today and tomorrow | `api.open-meteo.com/v1/forecast`, `models=` the place's models (below), `minutely_15` GHI, direct, diffuse | 15 min |
| Outlook and conditions, 7 days | the same, `hourly` irradiance, `cloud_cover`, `temperature_2m`, `precipitation`, `snowfall`, `snow_depth` | 1 h |
| What the satellites saw, last two days | `satellite-api.open-meteo.com/v1/archive`, `models=eumetsat_lsa_saf_msg`, `temporal_resolution=native` | 15 min, about 2 h late |
| History for learning | the same, `models=eumetsat_sarah3` | 30 min, 2–3 days late |
| Daily temperatures for the load | the forecast API, `past_days=56` | 1 h |
| Air temperature of the history, for the PV model's temperature bands | `historical-forecast-api.open-meteo.com/v1/forecast`, `hourly=temperature_2m`, `start_date`/`end_date` | 1 h |
| Place search (Admin) | `geocoding-api.open-meteo.com/v1/search`; a postal code alone: `nominatim.openstreetmap.org/search`, `postalcode`, `countrycodes` | — |

Both forecast requests ask the high-resolution models of the place's country
first and Open-Meteo's `best_match` last, in one request
(`weather.COUNTRY_MODELS`); each value comes from the first model that gives
it, so `best_match` fills what lies outside a regional model's grid or beyond
its reach (about 1 to 3 days ahead, MeteoSwiss ICON-CH2 about 5). Open-Meteo leaves out a model whose grid
misses the place instead of refusing the request.

| Country | Models, in order |
| --- | --- |
| France | Météo-France AROME (2.5 km), DWD ICON-D2 (2.2 km) |
| Spain | Météo-France AROME (north and centre) |
| Italy | ItaliaMeteo ICON-2I (2.2 km), DWD ICON-D2 |
| Germany | DWD ICON-D2 |
| Netherlands | KNMI HARMONIE-AROME (2 km), DWD ICON-D2 |
| Belgium | KNMI HARMONIE-AROME, DWD ICON-D2, Météo-France AROME |
| Poland | DWD ICON-D2 (west), DMI HARMONIE-AROME (2 km) |
| Austria | DWD ICON-D2 |
| Switzerland, Liechtenstein | MeteoSwiss ICON-CH1 (1 km), MeteoSwiss ICON-CH2 (2.1 km) |
| United Kingdom, Ireland | UK Met Office UKV (2 km) |
| Denmark | DMI HARMONIE-AROME, MET Nordic (1 km) |
| Norway, Sweden, Finland | MET Nordic, DMI HARMONIE-AROME |
| any other, or unknown | every regional model above, in the order ICON-D2, AROME, ICON-2I, KNMI, ICON-CH1, ICON-CH2, UKV, MET Nordic, DMI |

The country is the two-letter code the place search writes after the place's
name (`weather.place_country`); a place entered as coordinates has none. Only
ICON-D2 has native quarter hours; Open-Meteo interpolates the hourly
models. Quarter hours only `best_match` gave count as coarse, like the days
after tomorrow, even where `best_match` itself draws on a regional model the
table does not list.
Météo-France AROME France HD (1.5 km) is not asked: Open-Meteo gives no
irradiance for it. The snapshot's `status.weather_models` names the models
the steps came from, in time order, as the Forecast page and `emsctl
forecast` show them.

`satellite_radiation_seamless` is not used: before February 2026 it answers
the MTG grid, which holds nothing for those dates. A value Open-Meteo gives at
the end of its interval ("preceding 15 minutes mean") is stored at the start
of that interval. Budget: about 75 requests a day in operation, plus one
archive request per minute, a fortnight of missing days at most, while the
history is filled; Open-Meteo's
free tier allows 10,000 a day, counting a request over more than ten variables
or two weeks as several. A commercial key (`forecast.apikey`, set in
`config.json`; the Admin does not show it) switches the forecast's requests to
the `customer-` hosts; the Admin's place search stays on the free service.
It asks for the name alone: Open-Meteo answers no name with a postal code or
a comma beside it, so those are kept back and only rank the places found
(`weather.place_query`). The country chosen in the Admin becomes
Open-Meteo's `countryCode`; two letters typed after the name only rank, as
a region's abbreviation ("München, BY") may read as another country's code. A postal
code alone, or with two letters beside it, goes to OpenStreetMap's
Nominatim, as Open-Meteo knows the codes of few countries: in the country
chosen, or else first in the countries of the Admin's language
(`LANGUAGE_COUNTRIES`), then worldwide; two letters beside a four-digit code
are tried as a country and as the letters of a Dutch postal code, the Dutch
reading first in Dutch or with the Netherlands chosen. Every Nominatim
request after a search's first, retries included, waits a second, as its
usage policy asks. The answer then carries "© OpenStreetMap contributors,
ODbL" with a link to openstreetmap.org/copyright; Open-Meteo's carries "Place
search by Open-Meteo.com, location data by GeoNames, CC BY 4.0". The geocoding server leaves some new connections
unanswered, often within the TLS handshake; a search that does not open
within 3 s or answer within 6 s is asked again, three times in all. Every
request names the program and its project page in its User-Agent, as
Nominatim's policy asks of an application. The Admin keeps each answered
search for a day (`weather.PlaceCache`, 128 searches at most), so a search
repeated within it is not sent again; a failed one is. One
`weather.RequestGate` spaces all its Nominatim requests a second apart at
their start, whichever searches or tabs they serve. `forecast.nominatim_url`
(an operating value the Admin reads at each search; empty means OpenStreetMap's) points
postal codes at another Nominatim server, and `forecast.nominatim_enabled`
off sends them to Open-Meteo like a name: the policy asks that an
application can leave its server without a new release.

## What it learns

### PV

For each device and each PV input (`solar1`…`solar4`, and `total`), from the
half-hour bucket and the satellite irradiance of the same half-hour:

- **k = P / GHI** (W per W/m²), filed under the sun's azimuth bin (10°), its
  elevation bin (5°) and the sky class (clear from a clear-sky index of 0.75,
  mixed from 0.35, else overcast);
- per bin the **weighted median**, newer half-hours weighing more (half-life 90
  days); a bin counts from three half-hours.

Left out before learning (`learnable`): a device that was not available; a full
battery (SoC within one point of its maximum, or `soc_limit` 1) that was not
allowed to export (`grid_reverse` other than 1 and no surplus export); a battery
charging at 97 % of the most it ever took (`pack_out`, the device's charge;
`pack_in` is what the battery gives back). Left out afterwards: a day whose
clear and mixed half-hours delivered less than a quarter of what the first
fit expects (snow, a fault) — reported per device as `excluded_days`.

A forecast half-hour looks up its bin, then the eight around it, then the
input's median for that sky class, then `pv_kwp × 0.8 × GHI / 1000` for a device
with nothing learned yet. No forecast exceeds the 99th percentile of what the
input ever delivered. The **coverage** in the snapshot is the share of the
next 48 hours' daylight steps the input's own learned bin answers; the eight
around it do not count. The curve marks each daylight step (sun at 2° or
higher, irradiance above zero) with `pv_learned`, the share of the PV devices
whose own learned bin made it, `null` at night.

**Temperature bands.** With the history's air temperature (`weather_temperature`,
one value an hour, both half-hours of it taking it) the fit learns, per input,
a factor for each 5 °C band from −10 °C (all colder) to 40 °C (all warmer): what
the input delivers there against the band it saw most, measured within the
same bins: the log of each bin's median in each band (two half-hours at least)
is split into the bin's own level and the band's, by weighted least squares
over every bin and band at once, the most-seen band held at 1 and every factor
kept between 0.5 and 1.25. A sun position seen mostly on hot days so still
shows what the heat takes, against its own cooler days; a band no bin links to
the most-seen one stays unlearned. The bins are then learned from what came
divided by its band's factor: a bin holds what a sun position gives on an
ordinary day, a band what heat or cold make of it, whatever the cause: the
modules, the inverter, the rest. A band counts once 12 of its half-hours lie
in bins that hold another band too, the ones its factor rests on; the forecast
multiplies each step by the band of its hour's forecast temperature, an unknown
temperature or a band not counted by 1, and the past year's unused solar and
its modelled days take each half-hour's temperature the same way. The bands are
kept in `forecast_meta` (`temperature`, `{band: [factor, half-hours]}`) and
listed in the Plant view.

**Learning status** (`ems/forecast/learning.py`). A field is one bin's sun
position under one sky class; the model has learned it once its bin holds
three half-hours. The year's fields are the positions the sun reaches at 2° or
higher in the half-hours of the current calendar year at the place, each under
every sky class: about 214 positions, 642 fields, at 51° N. A month's fields
are the positions the sun reaches in that month, so months share fields; a
field learned in October counts for February. The fit keeps `sky_shares`, of
each UTC month's daylight half-hours in its history, the share it could learn
under each sky class (below 20 W/m² a half-hour is daylight it cannot learn
from). When the missing fields will be learned is estimated from the next day
on: each gathers, on every day the sun reaches its position, its half-hours
there times that month's share of its sky (a month the history lacks takes the
mean of the months it holds), until it holds three. The latest such day is
`finish`; a field that does not get there within two years counts as `rare`
instead. A full battery that holds the modules back delays it, which the
estimate does not see.

A scored day keeps `learned_share`, the mean of `pv_learned` over the steps of
the curve it was scored from (the kept curve; for the live forecast the latest
curve). A day counts as learned when that share is 0.95 or more; the accuracy
ranges of each PV forecast are also given apart for learned and for still
learning days. A curve with a daylight step (sun at 2° or higher) that makes
PV but has no mark gives no share: one kept before the steps were marked, and
the day the marks began, which its later hours alone would judge; a dawn step
below 2° makes PV without a mark. Those days count in
neither.

The dashboard's cause of a day (`accuracyCause` in
`frontend/dashboard-modern/src/lib/forecast.js`) calls a forecast missed when
it is off by more than 20 % of it and more than 0.2 kWh at once: on target
while neither the live nor the evening before's forecast missed, weather where
only the evening before's did, model where the live forecast missed too, still
learning on such a day with a learned share below 0.95. A missed day without a
share reads model.

### Load

The mean `house_load` per local half-hour and day type (Monday to Friday,
Saturday, Sunday) over eight weeks, newer days weighing more (half-life 14
days). Where daily consumption follows the daily mean temperature with
R² ≥ 0.5 and a negative slope, the profile is scaled by the forecast
temperature (0.5× to 2×).

### Errors

The relative error of the day-ahead PV forecast per sky class over 60 days,
once ten days of a class are scored (defaults: clear 10 %, mixed 25 %, overcast
40 %), and the day-to-day spread of the consumption (default 15 %). The
intraday PV forecast's error is learned the same way, apart: it is the spread
of the day a forecast is issued on from the time its intraday forecast is kept
from, half an hour before sunrise at the place (06:00 local on a day without
sunrise); before then, the days after it, and a sky class with fewer than ten
scored mornings take the day-ahead spread. An intraday forecast kept more than
two hours after that time (after a restart, say) already holds much of the
day's measured PV, so its score is marked `late_capture` and not learned.

## One forecast

Quarter-hour steps from now to the end of the seventh local day. Each step
takes the forecast's quarter hour where there is one and its hourly value
otherwise; a day beyond tomorrow, or without fine values, is `coarse` and its
PV spread widened by half.

The batteries are run through the steps (`battery.project`): PV first, each
device storing the same share of its own PV; a surplus up to the charge limit
(`max_charge_power_w`, else 1000 W) and the maximum charge; a deficit from the
batteries in proportion to what each holds above its minimum, up to the
discharge limit (`max_power`, else 800 W); the rest from the grid; 92 %
efficiency each way. Charge, minimum and maximum are the devices' latest
readings from the raw bucket, so a winter minimum counts as it stands.

The same run is repeated a hundred times with one PV and one load factor drawn
per local day from the error model, from a generator seeded with the issue
time. Each day's figures are the 10th, 50th and 90th percentile over the runs;
the chance of a full battery is the share of runs in which all batteries are
full at some step of that day. The level follows from that chance and the
surplus after a full battery (`forecast.level_*`), the surplus window from the
base run's PV minus load against `forecast.surplus_window_w`.

The snapshot carries the seven days, each device's days, 48 hours of curves
(PV, load and charge as percentiles, the flows of the base run, the clear-sky
PV and irradiance) and the status.

## Schedule

| Job | When |
| --- | --- |
| Weather forecast | every hour |
| Satellite actuals, last two days | every hour |
| History backfill, up to a fortnight of missing days | every minute until the satellites' irradiance covers four fifths of the daylight of every UTC day of `history_days` from the oldest half-hour on; then every hour a look for days still missing (half-hours the schema keeper writes after an upgrade, a gap after an outage); a day the archive did not answer for is asked again a day later |
| Air temperature of the history | every minute, at most 92 missing UTC days at a time, newest first, until every UTC day of `history_days` holds 20 hourly temperatures; a day that could not be had is asked again a day later; then every six hours, for the day before |
| PV and load models | once a night from 02:00 local, at the first start without a model younger than 36 hours, as soon as a backfill this run fetched is complete, and when the history's temperatures are first complete and the model holds no bands yet |
| Forecast | every 15 minutes and after new weather |
| Day-ahead capture (days after today) | the first forecast from 20:00 local, once a day: a capture stored before a restart counts |
| Intraday capture (today) | the first forecast from half an hour before sunrise at the place, once a day: before any PV, with the night's latest weather; 06:00 local on a day without sunrise (polar night, or polar day, when it holds the night's PV); a capture stored before a restart counts |
| Scoring yesterday | once a day, after the night's PV model has been learned: its energy and, hour by hour, the kept curves against the readings; the live forecast too, from the `latest` curve, where each past quarter hour holds what the last run before its end said: its day is the sum of its steps, scored only when the curve holds every step of the day, with the sky and place of the kept forecasts; a day it cannot score gets an `unscored` row instead, which no range reads and the rescoring leaves |
| Scoring the hours again | after the night's scoring, 7 days every 10 minutes: the days of the last 60 (two less than the minute bucket keeps, where it keeps fewer) scored before their hours or their live forecast were, each tried once per run, with the left-out mark they were scored with |
| The past year: held-back PV, grid energy, efficiencies | once a night, started between 03:00 and 06:00 local once the models and the learning's history are in: every local day of the last 365 not yet held, and the last two again, a week per minute; then the days without readings modelled anew; satellite irradiance for days before the learning's history fetched as it goes, a day asked at most once a day |

## Storage

`<prefix>_30m` ([InfluxDB](influxdb.md#the-forecasts-buckets)) holds the
half-hours the model learns from. `<prefix>_forecast`:

| Measurement | Tags | Fields |
| --- | --- | --- |
| `weather_actual` | `source` (`msg`, `sarah3`) | `ghi`, `direct`, `diffuse`, `seconds` |
| `weather_temperature` | `source` (`historical_forecast`), `place` | `temperature`, `seconds` (hourly) |
| `weather_forecast` | `series` (`fine`, `hourly`) | irradiance, `cloud_cover`, `temperature`, `precipitation`, `snowfall`, `snow_depth`, `seconds` |
| `pv_model` | `device`, `input`, `az`, `el`, `sky` | `k`, `n`, `spread` (at the fit's time) |
| `forecast_meta` | `kind` = `pv_model` | `fitted_at`, `model` (JSON: maxima, sky medians, kWp, inputs, excluded days, `sky_shares` per month, `temperature` bands per input) |
| `forecast_curve` | `issued` (`latest`, `dayahead`, `intraday`) | `pv_p10/50/90`, `load_p…`, `soc_p…` per quarter hour, `pv_learned` (daylight steps: the share of PV devices whose own learned bin made the step) |
| `forecast_day` | `issued`, `date` | `pv_kwh_p…`, `load_kwh_p…`, `import_kwh_p…`, `surplus_kwh_p…`, `full_probability`, `level`, `sky`, `issued_at` |
| `forecast_accuracy` | `issued`, `kind` (`pv`, `load`), `date`, `sky`, `place` | `forecast_kwh`, `actual_kwh`, `error_percent`, `excluded`, `late_capture` (intraday only: kept more than two hours after half an hour before sunrise), `unscored` (latest only: the day could not be scored live, so the rescoring leaves it; no forecast or actual), `hourly_deviation_kwh` and `hourly_actual_kwh` (the sum of each hour's distance between the kept curve and the readings, and what came, over the hours the curve covers in full and the readings hold; 0 and 0 when there is none), `learned_share` (PV only: the mean `pv_learned` of the day's curve; absent where a daylight step of the curve makes PV without a mark) |
| `forecast_flow` | `source` (`measured`, `modelled`) | per half-hour, at its start, in Wh: `unused_full_wh`, `unused_limit_wh`, `export_wh`, `import_wh`, `output_wh`, `charge_wh`, `ac_charge_wh`, `surplus_wh` (modelled only) |
| `forecast_efficiency` | `device` | per local day, at its midnight: the sums of each path's line (`direct_…`, `discharge_…`: `n`, `sx`, `sy`, `sxx`, `sxy`), each ratio (`pv_charge_…`, `ac_charge_…`: `n`, `given`, `got`) and the idle draw (`idle_n`, `idle_sum`) |
| `forecast_history_day` | — | per local day, at its midnight: `kind` (`measured`; `provisional`, a day on which a device charged while the model knew no charge ceiling for it, read again the next night; `empty`) |

On start the worker reads the last model back if it is younger than 36 hours,
so a restart does not relearn. While InfluxDB does not answer yet it asks again
before each attempt to learn; a model it cannot read is learned anew, and a
history found complete does not count as new.

The status file `forecast-status.json` in the live directory (`storage.live_dir`,
by default `live/` beside the runtime state, [storage.md](storage.md)) holds
`schema_version`, `state` (`starting`, `location_missing`,
`influx_unavailable`, `learning`, `ok`, `weather_stale`), `problems`
(event → reason), `backfill_done`, `publish` (`broker`, `connected`,
`last_publish_at`, `error`) and the last `snapshot`. It is
written when the forecast or the state changes, not every minute. A publish
`error` (a `forecast_publish_*` reason from `ems.config.forecast_publish_refusal`,
`refused_<code>` from the broker, `unreachable` while it cannot be reached,
or the exception's name) is shown on the
Forecast page, by `emsctl forecast` and by diagnose as `forecast_publish_failed`.

## The past year

`unused.py`, `efficiency.py` and `calculator.py`; read by the dashboard's
Forecast page (view `unused`), its Energy page (view `efficiency`) and the
battery calculator.

**Measured half-hours.** A half-hour counts where the grid meter's
five-minute means cover four fifths of it; they are split by sign, so a
half-hour that both exported and imported keeps both. Held-back PV is counted
only in the half-hours `learnable` leaves out as `battery_full` or
`charge_limit`, the latter against the charge ceilings the model learned
over its whole history (`PvModel.charge_ceilings`, kept with the model): the
PV model's power for the satellite irradiance minus what the device gave,
the part above 110 % of it (`NOISE_SHARE`). The devices'
output, battery charge (`pack_out`) and grid charge (`grid_input`) are kept
beside them.

**Modelled days.** A local day with no measured half-hour is run through
`battery.project` from the PV model, the load model and today's batteries,
starting at their minimum; a night half-hour needs no irradiance. Its
`surplus_wh` is export and held-back PV together.

**Efficiencies.** Five-minute windows of each device, with the battery power
its BMS measures (`battery_pack.flow_w`, summed over the packs), are sorted
into PV straight to the house (battery quiet below 5 W), the battery to the
house (no PV, no grid input), PV into the battery (no output), the grid into
the battery, and rest. A window whose output over input lies outside 0.3 to
1.05 is left out. A least-squares line input = slope × output + loss gives a
path's proportional efficiency (1 / slope) and its loss while running; a
ratio path is its energy out over in; a path needs 24 windows. The device's
own `pack_in` and `pack_out` equal its output or its grid input to the watt,
so without the BMS only the direct path is told, from windows in which the
device reports its battery idle. A day keeps the sums, so any range is their
sum.

**Calculator.** The year's half-hours are replayed in order with an extra
battery that starts empty. It is offered `unused_full_wh + export_wh +
surplus_wh`, never `unused_limit_wh`, and gives to `import_wh` less
`ac_charge_wh`, the grid energy the devices charged with. A pack is
offered its share of that and charges within its device's charge limit
less its share of the devices' charge, and gives within its discharge
limit less its share of their output, the share being one over the
devices with a battery; a second device works within its own powers. The
round trip's efficiency is split evenly between charging and giving; the
running loss is drawn per half-hour in which it gives, for a pack only
where the devices gave nothing; the standby counts every half-hour. A
history shorter than 365 days is scaled to one. The cost per stored kWh is
the battery's price over what it delivers in its lifetime. The knee is the
largest of the sizes 0.5 to 6 kWh up to which every added half kWh still
delivered at least half of what the first did, the energy delivered counted
before the standby, which is the same at every size. The dashboard keeps the
year's half-hours ten minutes and a curve per set of inputs other than the
size.

## Interfaces

- `GET /api/forecast` (dashboard, forwarded by the console):
  `{enabled, placed, status}` with the status file.
- `GET /api/forecast/series?view=today|weather|accuracy|plant|unused|efficiency`
  with `device`, `range` (`24h`, `48h`, `7d`; `7d`, `30d`, `90d`, `365d`;
  `30d`, `90d`, `365d`) and `input`: the views' series from InfluxDB, or
  `{available: false, reason}`. `accuracy` gives each day and, per kind and
  scored forecast (`pv_dayahead`, `pv_intraday`, `pv_latest` …), `days`, `deviation_kwh` (the sum of the
  days' |actual − forecast|), `actual_kwh`, `mean_absolute_percent`
  (`deviation_kwh` of `actual_kwh`), `bias_percent` (actual less forecast,
  of actual), `hourly_days` and `hourly_percent` (the hours' deviation of
  what came in them), without the days left out. `unused` carries the calculator's defaults:
  each scenario's, the measured efficiencies of the last 90 days, the bounds
  and the Energy page's price.
- `GET /api/forecast/calculator` with `scenario` (`pack`, `device`) and any of
  `capacity_kwh`, `efficiency`, `running_loss_w`, `standby_w`, `charge_w`,
  `discharge_w`, `price_per_kwh`, `feed_in_per_kwh`, `battery_price`,
  `lifetime_years` (clamped to `calculator.BOUNDS`), `curve=0` to leave the
  capacity curve out: `{year, months, curve, knee_kwh, scenario, prices,
  currency}`, or `{available: false, reason}` (`no_history` before the first
  night). Today's
  `issued.intraday` and `issued.dayahead` carry the `issued_at` of the
  captured forecast; the page names this morning's line by the intraday one.
- `POST /api/admin/forecast/places` (Admin, session and CSRF): `{name,
  language}` → `{places: [{name, region, country_code, latitude, longitude}]}`.
- MQTT under `ems-forecast/` (`publish.TOPICS` is the contract; the topic table
  in the user documentation is checked against it). The target is a profile of
  `zendure_mqtt.brokers`; a `zendure_cloud_mqtt` profile is refused. The built-in
  broker is offered only while `broker.json` has it switched on, with or without
  a profile holding its account (`credentials_ref` `ems-mqtt`): a save that
  turns publishing to it without one adds the profile a device found on it
  would get (`admin.mqtt_broker.host_address`, its port, that account), named
  `ems-mqtt` or, where another profile has that name, the first free
  `ems-mqtt-N` (`admin.operation_settings.provision_builtin_forecast_broker`);
  a save that leaves publishing as it was refuses nothing; with publishing
  already on to the built-in name it only puts back a missing profile. The credential staging
  keeps that account for an enabled profile no device reads from as a consumer
  that is not required (`collect_mqtt_credential_consumers`): staged where the
  discovery pool holds it, never blocking an apply where it does not. MQTT 5
  message expiry is twice the interval plus a minute; last will `status` =
  `offline`. On the built-in broker the EMS account has `topic write
  ems-forecast/#`, and `ems-forecast` is a reserved prefix.
- `emsctl forecast [--json]`, `emsctl forecast enable|disable`, and the
  `forecast_*` checks of `diagnose`, which read the settings as the EMS does.

## Log events

`forecast_started`, `forecast_weather_fetched`, `forecast_backfill`,
`forecast_backfill_done`, `forecast_temperature_history_done`, `forecast_model_fitted`, `forecast_load_fitted`,
`forecast_history_done`,
`forecast_snapshot`, `forecast_publish_connected`, `forecast_settings_changed`,
`forecast_stopped` (info);
`forecast_weather_failed`, `forecast_actuals_failed`,
`forecast_backfill_failed`, `forecast_temperature_failed`, `forecast_history_weather_failed` (Open-Meteo
refused or did not answer),
`forecast_<job>_error` for any other failure of a job (`weather`, `actual`,
`backfill`, `temperature`, `fit`, `load`, `score`, `rescore`, `history`, `snapshot`; InfluxDB, mostly), each retried
after the growing pause, and `forecast_publish_unavailable`,
`forecast_publish_failed`, `forecast_status_unwritten`, `forecast_failed`,
`forecast_start_failed`, `forecast_settings_unreadable` (warning, once per
reason).

## Costs

A forecast with three devices takes about half a second on a desktop CPU and
a few seconds on a Raspberry Pi 3, every 15 minutes, at a lower priority than
the control loop. Python runs one thread at a time: while it computes, the
control loop's network calls can wait a few milliseconds for their turn, and
the computation hands the interpreter on after each of its hundred runs. A
nightly fit reads the history in 30-day pieces. The snapshot is about 35 KB.

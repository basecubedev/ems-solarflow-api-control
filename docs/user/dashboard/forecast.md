# Forecast — PV, consumption and battery ahead

## Purpose

The **Forecast** page says what today, tomorrow and the week will bring: how
much PV, how much the house will draw, when the batteries will be full and how
likely that is, and how good the day will be. The same values go to your home
automation over MQTT if you want them there.

The forecast learns your installation from its own history rather than from a
description of it: for every PV input it learns how much power it makes for
each position of the sun and each kind of sky. East-facing modules, a south
roof, the chimney's shadow in the late afternoon: all of it is in what it
learns, and nothing has to be entered. It combines that with the weather
forecast of [Open-Meteo](https://open-meteo.com/).

The forecast never changes how the EMS controls your devices. It is for
reading and for your own automations; the control loop does not read it.

## What it needs

- **InfluxDB** switched on (the Analytics database). The forecast learns from
  its history and keeps the weather and its forecasts there, so it is switched
  on only while Analytics is, and Analytics is switched off only once the
  forecast is.
- **The installation's place**, as latitude and longitude.
- **Internet access** for the EMS, to fetch the weather. Without it the
  forecast keeps its last weather and says so; after six hours it marks itself
  as stale.

## Switch it on

While the forecast is off, **Dashboard → Forecast** says so first, then what
it does, that it goes online and what it sends, above an example day drawn
softly so its figures are not taken for yours. In the console its **Switch on
in the settings** button opens the forecast's own section of the settings, its
switch in hand. Switched on without a place, the section opens on the place
search, its head says **Place missing** until one is picked, and the Forecast
page says the same (in the console with an **Enter the place** button).

1. Open **Admin → Settings → Features → Forecast**.
2. Under **Find the place**, choose the **Country** if you like (it starts
   at **All countries** and is remembered in the browser), type your town's
   name and press **Search**, then click your place in the list (**Use**).
   A postal code or a region beside the name picks the right one of several
   towns of that name (`10115 Berlin`, `75001 Paris`, `Paris, FR`). A postal
   code alone is looked up in OpenStreetMap: in the country chosen, or else
   first in the countries of the console's language, then worldwide;
   `10115 DE` names the country, and a Dutch postal code (`1012 AB`) is
   understood as one. The place picked stays shown under **Location of the
   installation**, by its name and coordinates; **Change** searches again.
   Or open **Enter the coordinates by hand** and type **Latitude** and
   **Longitude**; a coordinate entered by hand clears the name.
   A place picked from the search also tells the forecast its country, which
   picks the weather service's high-resolution model for it. Without one,
   the forecast tries every regional model it knows.
3. Switch **Forecast** on and save. It starts within seconds; the EMS does not
   restart. While **Analytics** is off, the switch is held off and the section
   says **Needs Analytics**: switch on Analytics first.

Every setting of the forecast takes effect the same way, without a restart,
except the Open-Meteo key (below), which is read at the EMS's start.
`python3 emsctl.py forecast enable` and `disable` switch it in a terminal.
A corrected place fetches the weather of the new place and learns again; the
weather of the old one is not used.

On its first start the forecast fetches the weather the satellites saw over the
history it learns from (`History to learn from`, 365 days; InfluxDB's 5-minute
history covers a year), one fortnight per minute, and learns from it. The first forecast is there within minutes; the model gets
better as the history fills in, and it is learned again every night.

### Privacy

What leaves the EMS, and to whom:

| When | To | What |
| --- | --- | --- |
| The weather: every hour, and once a minute while the history fills; the past year's air temperature once, then each day the day before | Open-Meteo (OpenMeteo GmbH, Switzerland): `api.open-meteo.com`, `satellite-api.open-meteo.com`, `historical-forecast-api.open-meteo.com` | The place's coordinates, **rounded to about two kilometres** (0.02 degrees, the weather model's own grid) |
| You search for the place by name in the Admin | Open-Meteo's place search, `geocoding-api.open-meteo.com` | The text you type, the country chosen and the console's language |
| You search for a postal code (alone or with a country beside it) | OpenStreetMap's Nominatim (OpenStreetMap Foundation), `nominatim.openstreetmap.org`, or the server set in `forecast.nominatim_url`; none with `forecast.nominatim_enabled` off | The postal code, the country (without one chosen, the countries of the console's language, then none) and the console's language |

No name, no serial number, no measured value of your installation goes
anywhere; the place's name stays in the EMS, and the dashboard shows neither
it nor the coordinates. The forecast itself computes with the rounded place,
so its charts give back no more of it. Type only a town or a postal code into
the search, never a street or a name. Like every request on the internet,
each of them shows these services the internet address of the EMS's host.
Open-Meteo keeps its server logs, which can hold the coordinates asked for,
for 90 days ([terms and privacy](https://open-meteo.com/en/terms)); the
OpenStreetMap Foundation's
[privacy policy](https://wiki.osmfoundation.org/wiki/Privacy_Policy) covers
Nominatim. A search answered within a day is not sent again: the Admin keeps
the answer.

The Forecast page repeats the first row in one line beneath it while the
forecast is on; the place search in the Admin says the others beside the
search field.

### Licence

The weather data comes from Open-Meteo under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); the EMS processes it
into the forecast. Open-Meteo's free service is for **non-commercial use**,
which a private household is. If you run the EMS commercially, take an
Open-Meteo plan and enter its key as `forecast.apikey` in `config.json` and
restart the EMS; the Admin console does not show keys of this kind. The forecast's requests then use
Open-Meteo's customer service; the place search in the Admin stays on the free
one.

The place search shows where its answer comes from: Open-Meteo's places under
CC BY 4.0, their location data from [GeoNames](https://www.geonames.org); a
postal code's from OpenStreetMap, "© OpenStreetMap contributors" under the
[ODbL](https://www.openstreetmap.org/copyright). Nominatim's
[usage policy](https://operations.osmfoundation.org/policies/nominatim/)
allows searches a user starts, one a second at most, and Open-Meteo's terms name personal home automation as non-commercial use: the EMS sends one when
you press **Search**, waits a second between its requests, names itself and
its project page in each, and keeps the answers for a day. Should the
OpenStreetMap Foundation ask projects to leave its server,
`forecast.nominatim_url` points the search at another Nominatim server, and
`forecast.nominatim_enabled` off sends a postal code to Open-Meteo like a
name.

## The page

**Dashboard → Forecast** has seven views, chosen at the top; the page opens with
the one you chose last. Every chart of the page follows one rule: the colour
says what a line shows (yellow the PV, blue the consumption, violet the
charge), its stroke how it is known: dashed a forecast, solid or filled what
was measured, a shaded band a forecast's range, grey dots a line drawn for
comparison (this morning's forecast, a cloudless sky). Each view starts with
**How to read this view**, a fold that explains its parts in plain words; it
stays closed until you open it.

![The Forecast page, Today: the day's figures with PV, consumption, when the battery is full and the day level, and the power over the day with the forecast's range, the measured morning and this morning's forecast](../../assets/screenshots/dashboard/dashboard-forecast.png)

### Today and Tomorrow

- **Figures**: the PV of the day with its range (cautious to good), the
  consumption, when the batteries are full and how likely that is, the day
  rating, energy from the grid, the PV surplus no battery takes,
  self-sufficiency and the highest PV power. Today's PV, consumption, grid energy and surplus count
  the whole day: what was measured so far, which each figure also shows (for
  the surplus, what was exported), and the forecast for the rest.
  Self-sufficiency leaves out grid energy that charged the batteries, as the
  Overview does.
- **Power**: the PV the forecast expects with its range as a shaded band, and
  the consumption. Today adds what was measured so far and the forecast made
  in the morning, so you can see how it is doing. The two PV forecasts carry
  the time they were made: the newest one is renewed every 15 minutes, this
  morning's (the first from half an hour before sunrise) stays as it was made.
  The figures above the chart read the moment under the pointer; while nothing
  points at the chart they read now, and follow the clock, here as in the
  Weather view.
- **Time with PV surplus**: when PV is expected to exceed the consumption by
  the threshold (500 W). **Once the battery is full**: when the batteries are full and
  PV would be exported or curtailed — the best time for the washing machine.
- **Where the energy goes**: one bar per hour. Above the line, where the PV
  goes (into the house, into the battery, surplus); below it, where the house
  draws from otherwise (the battery, the grid).
- **Battery charge**: all batteries together, with the range, the charge at
  sunrise and when the minimum is reached.

With **Device** you can narrow the PV and the charge to one device.

### Week

Seven days as columns: PV and consumption with their ranges, the sky, the day
level and the chance of a full battery. Today and tomorrow come from the
fine forecast, 15-minute steps of a high-resolution regional model where one
covers your place, such as Météo-France AROME or DWD ICON-D2. The days after,
and today and tomorrow where no regional model covers the place, are
**less certain**, from Open-Meteo's best model for your place. Under the page,
**Weather model** names the models used and until when.
Click today or tomorrow to open it.

### Weather

The irradiance the forecast expects, what the satellites saw, and what a
cloudless sky would bring (grey dots); the temperature and the cloud cover;
rain and snow over the next 24 hours. Choose 24 h, 48 h or 7 days. The three
charts zoom together: zoom or move one and the other two show the same hours,
and **Reset zoom** in any of them returns all three.

### Accuracy

Every morning the forecast scores yesterday: three forecasts against what
came, for PV and for consumption, each by the same rules, so the three
compare. Each is named by when it was made: **evening before**, made the
evening before for the next day, the one to trust for what is decided before
the day; **morning**, made half an hour before sunrise with the night's newer
weather; **15 minutes before**, each quarter hour as the forecast, which runs
again every 15 minutes, last had it before the quarter hour ended. A day the
forecast 15 minutes before does not cover in every quarter hour is not scored
for it, and not tried again. Days scored before that score existed get it
afterwards, up to 60 days back where the minute readings still reach.

- **± …** is all the range's deviations together, divided by the energy that
  came, so a sunny day counts more than a dull one: *2.2 kWh of 13.1 kWh off*
  is ± 17 %. A December day with 0.1 kWh instead of 0.3 kWh hardly moves it.
- **Hour by hour** is the same for each hour: a day that came at the wrong
  hours scores here although its total was right.
- **… more came than forecast** or **… less came than forecast** says which
  way the forecast leaned on average: more came, it was too cautious; less
  came, it was too high.

The table lists each day, its sky as the symbol before the date (on a phone
beneath it), what was measured and, for each of the three forecasts, what it
said, how far what came was from it and that in percent of the forecast. Its
figures are kWh with two decimals, so a dull day's 0.31 kWh and 0.36 kWh stay
apart. On a phone they go without the unit, which stands once in each column's
head, and each forecast shows only its percent beneath it, or how far it was
off in kWh where it has no percent. A day the model left out of learning (snow
on the modules, a fault, curtailment it could not see) is marked **not
counted** and counted in none of the figures. On a phone the column of the
forecast 15 minutes before is headed **15 min before**.

Beneath each PV tile, **days the model knew** and **others** give the same ±
apart for the days the model made at least 95 % of the daylight from fields it
had learned itself, and for the others (see Plant).

**Model or weather?** lists the days once more: how much of each the forecast
15 minutes before made from fields the model had learned (**Learned**), how
far it was off, and the likely **cause**:

- **on target**: neither the forecast 15 minutes before nor the evening
  before's missed. A
  forecast misses when it is off by more than 20 % of it and more than 0.2 kWh
  at once, so a dull day's few hundred watt-hours do not count as a miss for
  their percent alone.
- **weather forecast**: the forecast 15 minutes before hit and the evening
  before's missed. The first already knows the weather from the satellites,
  so it was the weather forecast that was off.
- **model**: the forecast 15 minutes before missed too.
- **still learning**: the same, on a day the model made less than 95 % of from
  fields it had learned itself.

The learned share is kept from this version on; earlier days show a dash and
count in neither of the tile's two figures. Where such a day's forecast 15
minutes before missed, the cause reads model: the weather is ruled out, whether the model was
still learning is not known.

### Plant

What the forecast learned, as a map of the sky: north up, the horizon on the
rim, the zenith in the middle. Each patch of sun positions is shaded by how
much the selected PV input makes per W/m² there. An east-facing array glows on
the right, a west-facing one on the left, a shadow leaves a gap. The sun's path
today, at midsummer and at midwinter is drawn over it, and the patches the sun
reaches in the year that are not learned yet under the selected sky are
hatched.

![The Forecast page, Plant: the learned map of the sky of an east-facing device with the sun's paths and the fields not learned yet hatched, the model's figures, and what the model has learned of the year, by sky and by month](../../assets/screenshots/dashboard/dashboard-forecast-plant.png)

**What the model has learned** counts the fields of the year: every position
the sun reaches at your place in the year (10° of direction by 5° of height,
from 2° above the horizon), each under a clear, a mixed and an overcast sky,
about 640 in central Germany. A field is learned once the model holds three
half-hours of it. The card shows how many are learned, by sky and by month.
Months share sun positions: every February position comes again in October or
November, so a field learned in autumn counts for February too. It estimates
when the rest will be learned, from the days the sun reaches each missing field
and how often its sky came in that month over the past year; fields so rare
that they likely take longer than two years are counted apart. Hours in which
a full battery holds the modules back teach nothing, so they make it later.
**Temperature** in the same card lists, for each 5 °C band of air temperature,
what the plant delivers there against an ordinary day at the same sun position:
100 % is just that, 94 % at 30 to 35 °C means heat takes 6 %, whether through
the modules, the inverter or the rest. A band counts once it holds 12
half-hours; the forecast then takes each hour's forecast temperature through
it. The past year's temperatures come once from Open-Meteo when the forecast
starts, so the warm bands are there in winter too.

**Next 2 days from learned positions** among the model's figures, and
*next 2 days … learned* beside the forecast's time above every view, is the
share of the coming two days' daylight the model makes from fields it has
learned itself; the rest it estimates from neighbouring fields or the sky's
average. It is high once the last weeks are learned, since tomorrow's sun
stands where today's did, and says nothing of the rest of the year.

**PV inputs** compares each input's last 14 days with what it learned to make:
100 % is just that, a few percent either way is ordinary weather. An input
that stays well below its own curve while the others do not is marked
**Delivers less than usual**: soiling, a shadow that is new, or a fault worth
a look.
An input without a panel, or one connected only days ago, is neither listed
nor offered on the map.

### Unused solar

What the sun offered over the past twelve months that nobody took, and what
the house bought from the grid, month by month:

- **Held back, battery full**: PV a device did not take because its battery
  was full and it was not allowed to export. A device reports what it gave,
  not what it held back, so this is an estimate: what the PV model says the
  panels could have given at that half-hour's irradiance, minus what they gave,
  counting only the part above a tenth more than they gave.
- **Held back, charge limit**: PV held back while a battery charged as fast as
  it ever did. A larger battery does not lift this; more charge power does.
- **Sent to the grid** (above the line, drawn light) and **Bought from the
  grid** (below it, solid): what the grid meter counted. The legend's arrows
  say which side each lies on.
- Months before the EMS kept a history, or without readings, are modelled from
  the satellite irradiance, the learned PV and load models and today's
  batteries, and drawn hatched; a modelled month cannot tell export from
  held-back PV.

The first figures appear after the forecast's first night with the models and
the weather history in place, between 03:00 and 06:00; from then on every
night.

### Battery calculator

What one more battery would have done over the same twelve months. It is not
a yearly sum divided by days: the extra battery starts empty and lives through
every half-hour in order, filled only by what nobody took and emptied only
into what the house bought, leaving out what the devices themselves charged
from the grid. A summer that fills it every noon and a winter
that never does come out as they were, and so does a night the existing
battery already covers.

- **Battery on a device**: an extra pack on a device you have (DC). It charges
  within what the device's charge limit leaves beside its own battery, and
  gives within what its output limit leaves. No standby of its own.
- **Second device (AC)**: a second storage device charging from the house
  side, with its own charge and output power and its standby around the
  clock.

The inputs: usable capacity, round-trip efficiency, the battery's price and
lifetime, the electricity price (the Energy page's, `energy_savings.price_per_kwh`),
and a feed-in tariff for the export the battery would have stored instead.
**Advanced** holds the loss while running (drawn whenever the extra battery
gives while the device would otherwise rest), the standby and the powers.
Defaults: a pack 92 % with 18 W while running; a second device 90 %, 18 W and
4 W standby, the powers of an 800 W device. Where the history measured your
devices' efficiency, **Measured on your devices** offers it with **Use**. The
inputs stay in this browser.

The answer: the energy the house would have used from it per year (after the
standby), the savings, its full charges a year (the energy it delivers
divided by its capacity, so partial charges add up) and on how many days it was
full, the payback time and what each stored kWh costs over the battery's lifetime. When
that cost is above the electricity price, much of the capacity would stay
empty. The bars below show the same year for sizes from 0.5 to 6 kWh; up to the
**knee** every added half kWh still delivers at least half of what the
first did. The months show what the extra battery gave each month and
on what share of the days it got full. A history shorter than a year is
scaled to one, and the page says so.

## Day levels

| Level | Meaning |
| --- | --- |
| 0 — Poor | The batteries will very likely not be full (chance below 20 %); expect the grid |
| 1 — Fair | The batteries charge well, but full is uncertain |
| 2 — Good | The batteries will very likely be full (chance 60 % or more) |
| 3 — Excellent | Full early, with at least 2 kWh of surplus after that |

The thresholds are in **Admin → Settings → Features → Forecast → Day
levels** (Advanced).

## How good is it

The forecast is as good as the weather forecast. Clear and overcast days are
forecast well; a day of scattered clouds or thunderstorms over your roof is
not, and the range shows that. The **Accuracy** view tells you how it does for
your installation. The ranges are learned from its own past errors, so they
narrow as it proves itself. From half an hour before sunrise, today's range
is learned from the errors of the forecasts made that morning, before any PV,
the range of the days after from those of the forecasts made the evening
before.

## On MQTT, for home automation

Switch on **Publish over MQTT** under **Admin → Settings → Features →
Forecast → Home automation (MQTT)** and choose the **Broker** from the list:
the built-in MQTT broker while it is switched on under **Admin → Settings →
Add-ons**, with or without devices on it, the brokers that are switched on and
that a device or the grid meter reads from (the EMS keeps their accounts), and
brokers that need no stored account. Choosing the built-in broker the first
time gives the EMS its profile and account for it; the EMS uses them after its
next restart, which the console then offers. While the built-in broker is
switched off, the section says so, as a warning where the forecast publishes
there, with a link to the Add-ons tab, and a save that switches publishing on
to it, or turns it there, is refused; switching the broker off there names the
forecast among what stops. A Zendure cloud
broker is not offered, and a save that leaves publishing on without a broker
from the list is refused, as is one that takes the list's broker away. A broker
saved before that the list no longer holds is shown as *not available*. With
none to offer, the section says so. Guided Setup leaves publishing out; set it
up once the system runs. The values are published retained under
`ems-forecast/`, each as a plain number or an ISO time, sent when they change
and all of them every publish interval (300 s). On an MQTT 5 broker they expire
when the EMS stops sending them; `ems-forecast/status` turns `offline` on every
broker. A value the forecast
does not have is sent empty, which clears it. On the built-in broker the EMS's
own account writes them; an account with access to every topic can read and
write them, and no account can take `ems-forecast` as its topic prefix. The forecast never
reads back what it publishes.

| Topic | Value |
| --- | --- |
| `ems-forecast/status` | online or offline |
| `ems-forecast/issued_at` | When the forecast was issued, ISO time |
| `ems-forecast/summary` | The week as JSON |
| `ems-forecast/now/surplus_w` | PV beyond the consumption now (forecast), W |
| `ems-forecast/now/level` | Today's level |
| `ems-forecast/<day>/pv_kwh` | PV energy of the day, P50, kWh |
| `ems-forecast/<day>/pv_kwh_p10` | PV energy, cautious (P10), kWh |
| `ems-forecast/<day>/pv_kwh_p90` | PV energy, good (P90), kWh |
| `ems-forecast/<day>/load_kwh` | Household consumption of the day, P50, kWh |
| `ems-forecast/<day>/battery_full_at` | When the batteries are full (P50), ISO time; empty when unlikely |
| `ems-forecast/<day>/battery_full_probability` | Chance the batteries get full that day, 0 to 1 |
| `ems-forecast/<day>/soc_max` | Highest total charge of the day, P50, percent |
| `ems-forecast/<day>/import_kwh` | Energy from the grid, P50, kWh |
| `ems-forecast/<day>/surplus_kwh` | PV no battery takes (exported or curtailed), P50, kWh |
| `ems-forecast/<day>/self_sufficiency` | Share of the consumption covered without the grid, percent |
| `ems-forecast/<day>/level` | Day level: 0 poor, 1 fair, 2 good, 3 excellent |
| `ems-forecast/<day>/quality` | PV of the day against a cloudless day, percent |
| `ems-forecast/<day>/sky` | clear, mixed or overcast |
| `ems-forecast/<day>/surplus_window_start` | Start of the first window with PV beyond the consumption, ISO time |
| `ems-forecast/<day>/surplus_window_end` | End of that window, ISO time |
| `ems-forecast/<day>/export_window_start` | Start of the time after a full battery, ISO time |
| `ems-forecast/<day>/export_window_end` | End of that time, ISO time |
| `ems-forecast/device/<device>/<day>/pv_kwh` | The same per device |
| `ems-forecast/device/<device>/<day>/battery_full_at` | The same per device |
| `ems-forecast/device/<device>/<day>/battery_full_probability` | The same per device |

`<day>` is `today` or `tomorrow`; `<device>` is the device's name in lower
case with anything but letters, digits, `_` and `-` replaced by `_`.

### Examples

Start the washing machine when today is a good day and the surplus window has
begun — in **Node-RED**, two `mqtt in` nodes on
`ems-forecast/today/level` and `ems-forecast/today/surplus_window_start`, a
function node that checks `level >= 2` and that the window's start has passed,
and your switch. In **ioBroker** the MQTT adapter turns every topic into a
state (`mqtt.0.ems-forecast.today.level`), which a Blockly or JavaScript rule
reads the same way. In **FHEM**, an `MQTT2_DEVICE` subscribed to
`ems-forecast/#` carries every value as a reading.

## Recovery or next steps

| You see | Why, and what to do |
| --- | --- |
| *The forecast is switched off* | Switch it on under Admin → Settings → Features → Forecast; if its switch is held off (**Needs Analytics**), switch on Analytics first |
| *The forecast has no place yet* | Enter the place there |
| *The forecast is learning …* | It fetches the weather and learns; the first forecast follows within minutes |
| *No new weather for six hours* | The EMS cannot reach Open-Meteo; check its internet access |
| *InfluxDB is not set up* | The forecast needs InfluxDB; switch on Analytics |
| *MQTT publishing to … does not run* | The forecast cannot publish to its broker: none is chosen, the EMS does not know it (any more), its connection settings (TLS, port) are invalid, it is a Zendure cloud broker, it is switched off, the EMS keeps its account only while a device or the grid meter reads from it, its account could not be read, the broker refused the connection, or it cannot be reached. Choose the broker again under Admin → Settings → Features → Forecast, and check that it runs |

`python3 emsctl.py forecast` prints the same forecast in a terminal, and
`emsctl.py diagnose` names what the forecast lacks; both say when publishing
does not run (`forecast_publish_failed`).

How it works inside: [Forecast internals](../../technical/forecast.md).

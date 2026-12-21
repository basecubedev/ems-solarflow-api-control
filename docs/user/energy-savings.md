# Energy savings

What the dashboard calls savings, where it shows them, and how to make them
show your amount.

## What it is

The EMS counts the energy your inverters deliver, measured at their AC output,
and multiplies it by your electricity price. That is an estimate of what you
did not have to buy from the grid: it counts every kilowatt-hour the inverters
delivered, also one that went on into the grid, and none that reached the house
another way. It is not a bill. How the energy is measured:
[Energy and analytics](dashboard/energy.md#the-energy-page).

## Where you see it

- **Overview**: the **Savings today** tile, *at €0.35 per kWh delivered* with
  your price ([Overview](dashboard/overview.md#2--the-four-status-tiles)).
- **Energy**: every period card from **Today** to **Best day**, the months, the
  years and the lifetime total.

## Set your price

In the Admin Console, open **Settings & devices** → **Features** →
**Energy savings**:

| Setting | What it does |
| --- | --- |
| **Energy savings** | Switches the daily statistics on or off. On by default. |
| **Electricity price** | Your price per kWh. It is 0 until you enter one, and every saving then reads 0. |
| **Currency** | The currency the savings are shown in. EUR by default. |

Under **Advanced settings** in the same section:

| Setting | What it does |
| --- | --- |
| **Max sample gap** | A longer gap between two measurements, after a restart say, is not counted. 20 s by default. |
| **Time zone** | Where a day begins and ends for **Today**, **Yesterday** and the other periods. Europe/Berlin by default. |

## Good to know

- **A new price counts after a restart, from the next day on.** The Admin
  Console says the change needs the EMS to restart and offers **Restart EMS
  now**; the new price then counts from the first day that begins after it. A
  day keeps the price it started with, so no earlier day is recalculated.
- **Charging is not priced.** Energy put into a battery has saved nothing yet;
  its discharge, when it comes, is counted.
- **A gap stays a gap.** While the EMS does not run or no measurement arrives,
  nothing is counted and nothing is filled in.

The settings in full: [Configuration reference](../technical/configuration.md#energy-savings).

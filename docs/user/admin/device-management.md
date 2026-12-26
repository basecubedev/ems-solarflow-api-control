# Device management

## Purpose

Add, edit, disable, re-enable or remove inverters and grid meters, and switch
an inverter between its available connections — without hand-editing
`config.json`.

## When to use this workflow

- A new inverter arrived.
- You replaced or moved your grid meter.
- You want to take one inverter out of control temporarily.
- You want an inverter to run over a different connection (Local API ↔ Local
  MQTT ↔ Zendure MQTT).

## Prerequisites

- An installed EMS, and the console signed in — see
  [Maintenance](maintenance.md).
- For a new device: it is powered on and reachable (on the LAN, or publishing
  to a broker the search may use).

## Step-by-step instructions

### 1 — Open the devices

![Settings and devices on the Devices tab: Find devices with Search my network, What the search may use with broker credentials and the Zendure cloud key, and the MQTT mapping, and the devices — grid meter, Zendure MQTT broker and three inverters — with Add a device under them](../../assets/screenshots/admin/admin-settings-devices.png)

**Where:** **Settings & devices** → the **Devices** tab. The assistant's **Add
a device** tile and **Open the devices** lead straight here.

**What you see:** three cards.

- **Find devices** — **Search my network**, a field to **Scan** one address or
  range, and what the search looks at.
- **What the search may use** — the credentials for your own MQTT brokers, the
  passwords of Tibber Pulse bridges and the Zendure cloud API key; see
  [MQTT](mqtt.md) and [Tibber Pulse IR](../tibber-pulse.md).
- **Devices** — one card per device: the **Grid meter**, the **Zendure MQTT
  broker**, and each inverter (*Inverter 1*, *Inverter 2*, …) with its model,
  EMS name, address, serial and power, its connection (**Local connection**,
  *Zendure via your own MQTT broker*, *Zendure via the Zendure cloud*), a
  **Remove** button and, at the right end, its switch: on, the device is
  enabled; off, its name and icon grey out. Under them **Add a device** opens
  the list of what can be added by hand, in three groups: **Zendure** (over the
  local API or over MQTT), **Batteries of other makers** (Marstek Venus, Anker
  SOLIX) and **PV inverters and systems, read only** (SunSpec, OpenDTU,
  AhoyDTU, APsystems EZ1, Huawei SUN2000, Sungrow, Victron GX, E3/DC), each
  with a line on what it is. Picking one adds its card and closes the list;
  on a phone the list rises from the bottom edge.

**What it changes:** nothing. This is the saved configuration.

### 2 — Find a new device

![The search results after Search my network: INV_1, INV_2 and the grid meter in the settings, and a new SolarFlow 800 Pro with Add inverter and Ignore](../../assets/screenshots/admin/admin-settings-search.png)

**What you select:** **Search my network**.

**What it changes:** nothing. The search looks at mDNS, the recommended
networks, the networks of your devices, your MQTT brokers and, with a saved
key, the Zendure cloud. Nothing it finds changes anything until you add it and
save.

**Expected result:** *The search finished. Its results stay until you clear
them.*, a summary (*In the settings: 3 · new: 1 · not found: 0 · moved: 0*,
followed by *added to your changes* once you add something) and one card per
find, each with its state:

| State | Meaning | Its button |
| --- | --- | --- |
| **In the settings** | Saved as it is | — |
| **New** | Not in the settings yet | **Add inverter**, **Use as grid meter** or **Add as read-only device**; **Ignore** leaves it out of this search |
| **Not found** | In the settings, not found by this search | — |
| **Address changed** | The same device, found at another address | **Take the new address**; once taken, the card keeps **Address changed** and its button reads **Added** until you save |
| **Another connection** | A device you have, reachable another way | **Use this connection** — see step 5 |
| **Added to your changes** | Added in this session, not saved yet | — |
| **Identity conflict** | The find contradicts a device you have | — (refused on purpose) |

**What you select next:** the find's button, for example **Add inverter**.

**What it changes:** your unsaved changes only. The device appears under
**Devices**, opened, so you can check it.

**If it differs:** *The Zendure cloud was skipped: save an API key for it to
include cloud devices.* — see [MQTT](mqtt.md). **Clear results** forgets the
finds; your changes stay.

### 3 — Edit a device

![Inverter 1 opened with its switch on in the card's head, the note that it is included in the EMS settings, device name INV_1, device IP address, serial number, device output limit, minimum and maximum SoC, and Advanced settings folded away](../../assets/screenshots/admin/admin-settings-device.png)

**What you select:** a device's card, to open it.

**What you can change:** the switch in the card's head, the **Device name**, the
address, the **Serial number**, the **Device output limit**, the **Minimum
SoC** and **Maximum SoC**; under **Advanced settings** smart mode, the PV
size, the winter policy, PV priority, the battery size, AC discharge, AC
charging and the AC charge limit.

**What it changes:** your unsaved changes only. `config/config.json` is
untouched until you save.

**If it differs:** emptying a field **removes** that setting so EMS uses its
own default — that is intended. Leaving a password box blank **keeps** the
stored secret; **Clear the stored password** removes one.

### 4 — Disable, re-enable or remove

| Action | Effect | Reversible |
| --- | --- | --- |
| Switch the device off (the switch in its card's head) | EMS no longer reads or regulates this device. It stays in the settings, greyed | Yes — switch it on again |
| Switch it on | EMS regulates it again | Yes |
| **Remove** | The device leaves the settings | Only by adding it again |

> **Enabled belongs to the device, not to its connection.** Switching an
> inverter between Local API and MQTT **keeps** whether it is enabled: active
> stays active, and a device you switched off stays off. A connection change
> never silently turns a device on or off.

**Switched off in the settings, not just in control.** The switch in a card's
head switches the device off in the hardware settings: EMS no longer reads it.
A switched-off card is greyed with a dashed outline and keeps every setting, so
switching it on again needs nothing else.

A device added through the guided setup or here is **enabled** from the start.

**An E3/DC shown read only.** **Add a device** → **E3/DC** creates a card for
an E3/DC storage system: name, host or IP, Modbus port (502) and unit ID (1),
and its switch in the card's head — no serial and no control values, because EMS only reads it
and shows its PV, battery, inverter and grid on the dashboard. The guided setup
adds it on its own when the E3/DC is the grid meter. It counts as a read-only
device, not as an inverter, and at least one Zendure inverter is still needed.
The search finds an E3/DC with the default unit ID 1 and offers it twice: as a
grid meter (**Use as grid meter**) and as a read-only device (**Add as
read-only device**); one set to another unit ID is added by hand.

**An inverter read by an OpenDTU.** **Add a device** → **OpenDTU**
creates a card for one inverter an OpenDTU reaches, read over the OpenDTU's
web API without an MQTT broker: name, the OpenDTU's address, the inverter's
serial number as the OpenDTU shows it (left empty when the OpenDTU reads only
this one inverter), port (80), maximum age (60 seconds) and its switch. EMS
only reads it and never sets its limit; like an E3/DC it counts as a read-only
device, not as an inverter. The search finds an OpenDTU whose read-only access
is on and offers each inverter it reads as **Add as read-only device**, which
fills in the address and the serial; an OpenDTU on another port than 80, or one
that asks for a login, is added by hand. See
[Inverter read by an OpenDTU](../../technical/configuration.md#inverter-read-by-an-opendtu-opendtu_http).

**An inverter read by an AhoyDTU.** **Add a device** → **AhoyDTU**
creates the same card for one inverter an AhoyDTU 0.8 reaches: name, the
AhoyDTU's address, the inverter's serial number as the AhoyDTU lists it (left
empty when it reads only this one inverter), port (80), maximum age (60
seconds) and its switch. The search finds an AhoyDTU 0.8 and offers each
inverter it reads, like an OpenDTU's. AhoyDTU 0.9 is not read yet. See
[Inverter read by an AhoyDTU](../../technical/configuration.md#inverter-read-by-an-ahoydtu-ahoydtu_http).

**An APsystems EZ1.** **Add a device** → **APsystems EZ1** creates a card for
an EZ1 microinverter: name, address, port (8050) and its switch. Switch
**Local Mode** on in the APsystems app first. The dashboard shows the power of
its two inputs and their sum as its output; at night, when the EZ1 has no
power and does not answer, it shows 0 W. The search finds an EZ1 in daylight,
with Local Mode on, and offers it as **Add as read-only device**. See
[APsystems EZ1](../../technical/configuration.md#apsystems-ez1-apsystems_ez1).

**A PV inverter read over SunSpec.** **Add a device** → **SunSpec inverter**
creates a card for a PV inverter that serves SunSpec models over Modbus TCP,
such as a SolarEdge, Fronius, KOSTAL or SMA inverter: name, address, port
(502; SolarEdge and KOSTAL often use 1502), unit ID (1; KOSTAL uses 71, SMA
126) and its
switch. Switch Modbus TCP on in the inverter first. The dashboard shows its
output, its PV and each MPPT input the inverter lists; EMS only reads it and
never controls it, and like an E3/DC it counts as a read-only device, not as
an inverter. The search asks port 502 (an SMA at unit ID 126 as well), and
1502 where 502 finds nothing, and offers an inverter it finds as **Add as read-only device**, named by its maker,
with its port and unit ID; a SolarEdge with its meter is offered twice, as the
grid meter and as the read-only inverter. A SolarEdge takes one Modbus
connection at a time: when its meter is the grid meter, EMS reads both over
that one connection, and no other program may hold one to it. Write its address
the same way in both entries. While EMS reads a SolarEdge, the search's own
connection may be refused and the search not find it. See
[PV inverter read over SunSpec](../../technical/configuration.md#pv-inverter-read-over-sunspec-sunspec_modbus).

**A PV inverter read over its maker's Modbus map.** **Add a device** →
**Huawei SUN2000** creates a card for a Huawei inverter: name, the SDongle's
address, port (502; 6607 at the inverter's own Wi-Fi) and unit ID (1; 0 at the
inverter's own Wi-Fi) and its switch. Switch Modbus TCP on for the SDongle in
the FusionSolar app first. The dashboard shows its output, its PV and its
first four strings; EMS only reads it. When its meter is the grid meter, EMS
reads both over one connection. **Add a device** → **Sungrow SG or SH** does the same
for a Sungrow SG or SH: the WiNet-S's address, port 502 and unit ID 1; the
dashboard shows its output, its PV and MPPT 1 and 2, an SH's battery not.
**Add a device** → **Victron GX** shows the PV of a Victron system: the GX's
address, port 502 and unit ID 100, with Modbus TCP switched on under Settings
→ Integrations on the GX; its three inputs are the DC-coupled PV, the
AC-coupled PV on the output and on the grid side. The search finds all three
kinds on port 502 and offers them as **Add as read-only device**. See
[PV inverter read over its maker's Modbus map](../../technical/configuration.md#pv-inverter-read-over-its-makers-modbus-map).

**Add a device** → **Marstek Venus** adds a Marstek Venus (E, A, D,
C) reached over its Local API: its address and the UDP port set in the Marstek
app (30000 by default; switch the Local API on there first). It is read only
until you set **Let the EMS control it**; the EMS then shares its target
with the other devices, but writes to the battery only while **Allow Marstek
control writes (experimental)** is on, on the **Safety** tab under **What EMS may change**; it is off by
default because control is not yet confirmed on a real battery. The search
finds a Venus on its Local API port. See
[Marstek Venus battery](../../technical/configuration.md#marstek-venus-battery-experimental).

**Add a device** → **Anker SOLIX** adds a Solarbank Max AC,
Solarbank Max, XE AC, XE or Solarbank 4 E5000 Pro reached over Modbus TCP: its
address, port 502 and unit ID 1 unless you changed them (switch Modbus TCP on
in the Anker app first). It is read only until you set **Let the EMS control
it**; the EMS then switches the battery to third-party control and shares its
target with the other devices, but writes to it only while **Allow Anker
control writes (experimental)** is on, on the **Safety** tab under **What EMS
may change**; it is off by default because control is not yet confirmed on a
real battery. The battery has no timeout of its own: if the EMS stops without
handing it back, it keeps its last power. The search finds it by its serial
number. See
[Anker SOLIX battery](../../technical/configuration.md#anker-solix-battery-experimental).

### 5 — Change the grid meter, or an inverter's connection

**The grid meter:** open its card and choose the **Meter type** (Shelly,
everHome EcoTracker, HomeWizard P1 Meter, powerfox poweropti, a DSMR P1 bridge,
Tasmota, Zendure D0 / Smart Meter 3CT over HTTP, a meter over Modbus TCP
(E3/DC, SunSpec, Huawei, Sungrow, Carlo Gavazzi EM24, Victron GX, smart-me,
IAMMETER, Wibeee), a
Tibber Pulse IR bridge, or an MQTT meter), then its address
or topic. A HomeWizard P1 Meter is also paired once: click **Pair with the
meter** and press the button on the meter within a minute, then save. A Tibber
bridge also needs its password, picked from the bridge passwords saved under
*What the search may use*; it is an experimental meter
([Tibber Pulse IR](../tibber-pulse.md)). Changing the
type removes the fields the new type cannot use — an HTTP meter's address does
not linger on an MQTT meter — while keys you added by hand stay. A port belongs
to its protocol: switching between two HTTP meters keeps it, switching to an
E3/DC sets the Modbus port 502, switching to an MQTT meter removes it. Only one
grid meter can be active. **Set up another grid meter** keeps the active one,
with all its settings, as a greyed *Grid meter, switched off* card below, and
the search asks the same when it finds a meter (*Keep the current one switched
off* or *Replace it*). Switching a kept meter on makes it the active one and
switches the active one off in its place; **Remove** deletes a kept meter.

**An inverter's connection:** the search is a list of *connections*, not just
of devices. A second connection for an inverter you already have shows
*Already set up as INV_1 via …* and offers **Use this connection**.

**What it changes:** that one logical inverter moves to the other connection in
your unsaved changes; the EMS name, the enabled state and the common values are
kept. Only one connection to an inverter is ever active, so the page asks about
the one it leaves: **Keep the current one switched off** keeps it as a greyed
entry named after the inverter and the connection (*WR1 (MQTT)*), so you can
switch back without setting it up again; **Replace it** drops it. The card says
which connection a kept entry belongs to; switching it on moves the inverter
back — its name, values, history and schedules — and the connection in use goes
off, named after its own connection. The check before saving refuses two active
connections to one inverter. The search shows a kept connection it reaches as
*Kept, switched off* and offers **Switch this connection on**; a kept Local API
connection found at another address is switched on there.

**If it differs:** a connection that would lose output control is offered as
**Replace the control connection**, with a warning naming why; the check before
saving shows the change too. A switch the backend refuses — two different
serials on one route, or an identity it cannot resolve — is an **Identity
conflict**, refused on purpose.

### 6 — Check and save

**What you select:** **Check changes** in the bar at the foot of the page, then
**Save and apply**. See [Maintenance](maintenance.md#5--check-and-save).

**What it changes:** `config/config.json` is written, after a backup of the
current settings.

**Expected result:** **Settings saved**. Adding, removing or moving a device
generally needs EMS to read the new settings: the result says *Some changes
take effect once EMS restarts.* and offers **Restart EMS now**, which asks
first, restarts right there and then says how it went; **Follow it in
Services** opens the details. A device the MQTT mapping dialog adds at once,
with no other changes waiting, ends in the dialog's own restart step first;
**Add to the EMS**, **Move to this broker** and **Try again** on a mapped
device's row save at once too and bring the restart offer below the mapped
devices into view, see [MQTT mapping](mqtt-mapping.md).

**If it differs:**

- **Save and apply is not offered after an edit** → intended. Check the changes
  again; what you saw checked is exactly what gets saved.
- *The devices, grid meter or broker changed elsewhere since you began changing
  them.* → another session saved device changes. **Discard device changes**
  and make yours again.

Live-changeable runtime values are a different thing — see
[Dashboard runtime settings](../dashboard/runtime-settings.md).

## One inverter, several connections

A single physical inverter can be reachable over Local API, a local MQTT broker
and Zendure cloud MQTT at the same time. That is **three connections to one
device**, not three devices.

- The console keeps **one** logical inverter and shows the connection it uses.
- In the guided setup, the **Search order** picks the preferred connection, but
  moves a device on its own **only when the new connection keeps output
  control**. Otherwise you are asked, with both connections named.
- A serial-less Cloud MQTT inverter you selected before its serial was known is
  recognised as the **same** inverter once discovery reports that Cloud route
  carrying a physical serial. It keeps its name, stays one card, and is never
  offered as a second device to add.

## Why a device is read-only

Output control is **not a checkbox**. It follows the exact model and the write
route, and it fails closed. An MQTT inverter's card shows the **Write
protocol**, **Validation**, **Supported operations**, **Control readiness now**
and **Output control** — *Available*, or *Not available:* with the reason:

- **Unknown model, read only**, no model, or conflicting model evidence → the
  device stays read-only (*choose the exact model*).
- An **external device** (read over MQTT from the `ems-solarflow/<id>/…` topics)
  is read-only by design — see [External devices over MQTT](../external-devices.md).
- A hardware *generation* or topic family alone never authorises writes — but
  it never blocks one either.
- The write route is `iot/<productKey>/<deviceId>/…`. If the **Product key** or
  the **MQTT device ID** is missing, readiness names what is missing; the device
  reads values until the route is complete.
- The **broker source** matters too: a generation whose write route the broker
  does not carry reads *output control is not verified for this MQTT broker*,
  while the Zendure cloud carries it for a supported model.

See [Supported setups](../supported-setups.md) for what is validated on real
hardware.

## Two identity fields, and why

An MQTT inverter has two separate fields:

| Field | What it identifies |
| --- | --- |
| **Serial number** | The inverter itself — telemetry matching and duplicate detection |
| **MQTT device ID** | The exact device ID in the MQTT topics a control write targets |

**The serial number is never used as the MQTT route.** A device that only
reports values needs only the serial.

## What happens in the background

The backend — not the browser — decides:

- **Identity** — from the trusted serial and the scoped route, never from a raw
  Cloud route id or a display name.
- **Candidate state** — which connections genuinely exist right now.
- **Exact check authority** — that what is saved is what you saw checked.

The browser renders and collects input. It never authorises a device change.

## Warnings and common problems

| Symptom | Meaning | What to do |
| --- | --- | --- |
| **Identity conflict** | Two different serials on one route | Refused on purpose. Check which device really owns that route |
| **Not found** for a device you have | The search did not reach it this time | Check the device and the network, search again |
| **Address changed** for a device you have | The search found it at another address | **Take the new address** if the device really moved |
| Save refused, changes kept | The saved settings changed meanwhile | **Discard device changes**, make yours again, check and save |
| A device reads values only | Model or route not proven | See [Why a device is read-only](#why-a-device-is-read-only) |
| A device seems to have vanished after a switch | It did not — one device, new connection | Look at the connection on its card |

## Recovery or next steps

- MQTT specifics → [MQTT](mqtt.md)
- What the dashboard shows per device →
  [Dashboard devices](../dashboard/devices.md)
- Before enabling live writes → [Safety](../safety.md)
- Report hardware that works (or does not) →
  [Supported setups](../supported-setups.md)

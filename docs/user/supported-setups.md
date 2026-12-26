# Supported Setups

Use this page to check whether your setup is likely to fit EMS before you start
editing config. It is a user-facing compatibility overview, not the full config
reference. For exact keys and values see
[configuration.md](../technical/configuration.md) and, for Admin Console
discovery, [admin-discovery.md](../technical/admin-discovery.md).

## Recommended Setup

- Docker Compose (Admin Console is the recommended path)
- at least one supported Zendure connection — **Local API**, **Local MQTT**, or
  **Zendure cloud MQTT** — with the credentials or network identifiers that
  transport needs (Local API is recommended for ZenSDK models because it is
  local and low-latency)
- one supported grid meter
- EMS is the only controller writing Zendure `outputLimit`
- dashboard reachable only on your trusted local network

## Device support status

Each device below carries one status. It describes **how much confidence we have
that control/telemetry works on that exact hardware** — not how good the device
is:

- **Validated** — confirmed working on real hardware, by the maintainer or by
  a user's report. Every Validated entry is listed under
  [Validated devices](#validated-devices) with the connection(s)
  tested and who confirmed it.
- **Family-supported** — shares the exact API/reader protocol of a Validated
  device (same ZenSDK line, same meter reader). Expected to work, but not
  individually confirmed.
- **Reverse-engineered** — the write/telemetry protocol was implemented from
  external community projects or public/vendor documentation and has **not**
  been confirmed on real hardware by anyone.

The maintainer tests on a **SolarFlow 800 Pro 2** and a **Shelly Pro** grid
meter and has read an **E3/DC S10 M4**, so only that hardware is Validated
first-hand. Everything else relies on
the shared ZenSDK protocol or on community help — please [report your results](#help-improve-compatibility)
so more devices can move to Validated.

## Validated devices

Confirmed working on real hardware. This is the ledger the statuses above point
at — a device you report working reaches it with your report, see
[Help improve compatibility](#help-improve-compatibility).

Every row is backed by a concrete evidence statement. Devices tested first-hand
by the maintainer are listed as **Maintainer hardware**, a user's report as
**User reported**. A device only earns a row here once a real
hardware test is recorded, so the Zendure smart meters —
whose shared local-HTTP reader is exercised only by the automated test harness —
are not listed until a physical report confirms them.

| Device | Connection(s) tested | Validated by | Evidence |
|---|---|---|---|
| SolarFlow 800 Pro 2 | Local API + Zendure cloud MQTT | Maintainer | Maintainer hardware |
| Shelly Pro (grid meter) | Local HTTP (RPC status) | Maintainer | Maintainer hardware |
| SolarFlow 800 Plus | Local API | User | User reported |
| SolarFlow 2400 Pro | Local API | User | User reported |
| TSUN inverter via OpenDTU (MQTT mapping) | Local MQTT (`ems-solarflow/<id>/state`) | User | User reported |
| E3/DC S10 M4 (grid meter, read-only device) | Local Modbus TCP (`e3dc_modbus`), read only | Maintainer | Maintainer hardware |

## Supported Zendure Devices (Local API / ZenSDK)

EMS controls Zendure SolarFlow devices through the local Zendure API /
ZenSDK-compatible HTTP API. Known ZenSDK-compatible models:

| Model | Status | AC charging | Notes |
|---|---|---|---|
| SolarFlow 800 Pro 2 | Validated | **Measured** (1000 W) | Maintainer hardware; ZenSDK local HTTP control **and** Zendure cloud MQTT control confirmed. |
| SolarFlow 800 | Family-supported | Catalogue (800 W) | Not measured here. |
| SolarFlow 800 Plus | Validated | Catalogue (1000 W) | User reported over the Local API. AC charging not measured here. |
| SolarFlow 800 Pro | Family-supported | Catalogue (1000 W) | Not measured here. |
| SolarFlow 1600 AC+ | Family-supported | Catalogue (1600 W) | Not measured here. |
| SolarFlow 2400 AC | Family-supported | Catalogue (2400 W) | Not measured here. |
| SolarFlow 2400 AC+ | Family-supported | Catalogue (2400 W) | Not measured here. |
| SolarFlow 2400 Pro | Validated | Catalogue (2400 W) | User reported over the Local API. AC charging not measured here. |
| SolarFlow 3000 Mix AC+ | Family-supported | Catalogue (3000 W) | Not measured here. |
| SolarFlow 4000 Mix AC+ | Family-supported | Catalogue (4000 W) | Only the Mix variant of the 4000 exists; the plain "4000 AC+" name is still accepted. |

### Why AC charging is tracked per model

Every ZenSDK model builds the identical charge command through the identical
code path. That proves the command is well formed — it does not prove a given
model has an AC charge path at all, and a wrong assumption there would have the
EMS ask unknown hardware to draw from the grid. So the permission is a per-model
fact, and each row says what it rests on:

- **Measured** — the command was written to that model and the device drew the
  commanded power. Only the maintainer's 800 Pro 2.
- **Catalogue (N W)** — Zendure's own datasheet, manual or support article
  records an AC input for battery charging, and N W is the charge power it
  states. Enabled, not confirmed here. The limit comes from the device's own
  `chargeMaxLimit`, capped by that rating; a device that reports none uses the
  rating (see [AC charging](../ac-charging.md)).
- **No AC charge path** — the catalogue says the model cannot charge from AC.
  The EMS refuses with a stable reason rather than failing silently.

A model enabled from the catalogue that turns out not to charge fails quietly:
the command is accepted and no current flows. The EMS watches for exactly that
and logs `ac_charge_not_delivered` — if you see it, please open a report with the
trace so the row can be corrected.

A full battery passing all its PV to another device's AC charge (the app's
export switch, see [Safety](safety.md)) has not been measured here on any of
these models; the EMS relies on one report in Zendure-HA (#1667) for it.

### Device settings

Every ZenSDK model above can have its light, fan, buzzer and battery heating
kept by the EMS over the Local API, each where the device's report carries it
(see [Device settings](../technical/runtime-state.md#device-settings)):

- **Light** (`lampSwitch`) and **Fan** (`Fanmode`, `Fanspeed`) — written and
  read back on the maintainer's SolarFlow 800 Pro 2.
- **Buzzer** (`buzzerSwitch`) and **Battery heating** (`autoHeat`) — offered
  only where the inverter reports them; the 800 Pro 2 reports neither, so they
  follow Zendure-HA and have not been written on hardware.

Over MQTT, and on the Hub, Hyper and AIO models, the EMS writes no device
settings.

Each Zendure device configured over the **Local API** needs a local IP address,
serial number, max power, battery size, PV size / priority metadata, and min/max
SOC limits. Devices reached over **Local MQTT** or **Zendure cloud MQTT** are
identified by their broker profile, product key and device/serial instead of an
IP address.

Avoid assuming support for a model only from the name. Use tested/known setups
where possible, and open an issue with diagnostics if your device payloads look
different from the supported local API behavior.

## Zendure MQTT device generations

Devices can be connected over MQTT — either through your own local broker or the
Zendure cloud broker (see [connection-types.md](connection-types.md)) — for
telemetry and for output **control**. MQTT output control is supported where a
verified write protocol exists, and it is a first-class EMS transport: a
supported inverter joins the same control loop, target calculation,
distribution and safety gates as a local API device.

Control eligibility requires all six conditions:

1. an **exact supported hardware model** resolved from verified device evidence;
2. a **compatible broker transport**;
3. a **verified write protocol** for that exact model;
4. a **broker connection that carries that write route** — the Zendure cloud
   broker always does; a local broker does where it was seen publishing the
   device's own JSON report topics;
5. an **enabled control capability** (`write_output_limit`) on the device; and
6. the matching **enabled transport write gate**
   (`allow_mqtt_local_control_writes` or
   `allow_mqtt_zendure_control_writes`).

Topic family and generation are evidence and telemetry grouping only. Observing
a legacy JSON layout does not by itself enable writes or prove the hardware
model. Unknown or conflicting model evidence keeps the device telemetry-only
until you review and correct the model. A device reached over a **local** broker
that only publishes ZenSDK scalar metric topics — typically a bridge or Home
Assistant integration republishing values — stays telemetry-only: there is no
evidence yet that such a broker relays a command back to the inverter. The same
device on the **Zendure cloud broker** is fully controllable. Transport write
gates are on by default and can be switched off for read-only validation.

The **SolarFlow 800 Pro 2** MQTT output-control path is **Validated** on the
maintainer's own hardware over the Zendure cloud broker; the other ZenSDK models
share its exact write profile (Family-supported). The older Hub/Hyper generations
carry a **Reverse-engineered** write profile that has not been validated on
physical hardware. Please report results (see below).

| Generation | Example models | Connection | Status |
|---|---|---|---|
| New SolarFlow / ZenSDK | SolarFlow 800 Pro 2 / 800 Plus / 2400 Pro (Validated); 800 / 800 Pro / 1600 AC+ / 2400 AC / AC+ / 4000 AC+ (Family-supported) | Local API (preferred), plus output **control** over Zendure cloud MQTT | ZenSDK output control uses the exact-model `zensdk_properties_write` profile; **Validated on the maintainer's 800 Pro 2** (Local API + cloud MQTT) and on users' 800 Plus and 2400 Pro (Local API), other ZenSDK models Family-supported. Over a **local** broker seen publishing scalar `Zendure/sensor/…` topics only, the device stays telemetry-only until that write path is verified on hardware. |
| Older Hub / Hyper | Hub 1200, Hub 2000, Hyper 2000, AIO 2400, Ace 1500, SuperBase V | MQTT control (local or cloud) | Reverse-engineered: exact listed models carry a legacy JSON write profile derived from external projects; that JSON report family is the local-broker path that stays enabled. Control still requires capability and transport gates; not confirmed on maintainer-owned physical hardware (Ace 1500 / SuperBase are telemetry-only). |
| Any device via API key | Any Zendure device | Zendure cloud MQTT | Telemetry supported; saving the settings provisions the runtime broker credential; control requires an exact supported model and every control-eligibility condition above. |

## The appliance image

The dedicated Raspberry Pi image is held to the same vocabulary as the inverter
support above.

| Component | Status |
|---|---|
| Appliance image (Pi 4 / Pi 5) | **Reverse-engineered** — built in the builder VM and inspected against its contract, and the release gates pass end to end for both boards. No board has booted it |
| Appliance image (Pi 3 / 3B+) | **Partly confirmed** — one Pi 3B+ has booted the single-slot image from microSD since 2026-08-29, grown its root, brought up the agent and web service, and fetched and installed signed Manager packages over HTTPS. EMS and InfluxDB on it, and 1 GB of RAM against all of them, are unmeasured. See [hardware validation](../appliance/hardware-validation.md) |

Everything about it is tested without hardware: the package installs and its
services start on a booted aarch64 guest under emulation, the update mechanism
runs against a real Docker engine, the built image is unpacked and checked
against its contract, and the release gates declare what each run proved. None
of that is a Raspberry Pi.

What only real hardware settles:

- whether the image boots a Pi 4 or a Pi 5 — only a Pi 3B+ has booted it
- behaviour when power is cut mid-update
- whether a Pi 3's 1 GB of RAM carries Docker, Admin, EMS and InfluxDB together
- whether an expired verify deadline reverts a package on a board — only the
  confirming branch has been seen on hardware
- SD-card wear

Until someone runs one and reports back, "hardware-ready" would be a claim
without evidence. See the [appliance guides](appliance/index.md).

## Help improve compatibility

Only the maintainer's own hardware is tested first-hand, and the MQTT paths
above need real-device reports most. Please open a
[Device compatibility report](https://github.com/basecubedev/ems-solarflow-api-control/issues/new?template=device_compatibility_report.yml)
for **both** working and problematic devices — include the device model,
firmware version, connection type and sanitized logs (remove serial numbers,
tokens, passwords and public IPs first).

A report that a device works is what lets it be marked as working on this page:
it moves that model up to **Validated** and into the
[validated devices](#validated-devices). The next person with the
same device then knows it works before buying it. A report about a device that
does not work helps just as much. The **About & licenses** page of the
dashboard, the Admin console and the Appliance Manager links the same form.

## Supported Grid Meters

| Type | Config value | Status | Notes |
|---|---|---|---|
| Shelly Pro | `shelly` | Validated | Uses the RPC status endpoint; maintainer hardware. |
| Shelly Plus / Gen2 / Gen3 | `shelly` | Family-supported | Same RPC status reader as the Shelly Pro. |
| Shelly 3EM Gen1 | `shelly_3em_gen1` | Reverse-engineered | Uses the classic `/status` endpoint; implemented from the Gen1 protocol, not confirmed on maintainer hardware. |
| EcoTracker | `ecotracker` | Reverse-engineered | Uses the local API path implemented by EMS; not confirmed on maintainer hardware. |
| HomeWizard P1 Meter | `homewizard_p1` | Reverse-engineered | Implemented from HomeWizard's published local API v2 (HTTPS, `/api/measurement`, `power_w`). Pair the meter once by pressing its button, in the Admin Console or with `emsctl config init`; the EMS reads only the paired meter and holds when its readings stop moving. A DSMR 5 meter sends a reading every second, an older DSMR 4 meter only every 10 s; the meter's time stamp tells each new reading and the EMS regulates once per reading; only a P1 Meter that sends no time stamp needs a loop interval of 11 s or more with DSMR 4 (see [Configuration](../technical/configuration.md#homewizard-p1-meter-homewizard_p1)). Not confirmed on real hardware. |
| powerfox poweropti | `powerfox_poweropti` | Reverse-engineered | Reads the local API (`GET /value` with the `X-API-KEY` header, OBIS `1.7.0`), which needs the powerfox PRO service and firmware 2.02.07 or later; the API key is the device ID on the label. Implemented from the python-powerfox library, not from a powerfox document, and not confirmed on hardware: in particular how the poweropti reports export is unconfirmed, so the EMS reads a negative `1.7.0` and, where sent, `2.7.0` as export. Holds when the poweropti's time stamp stops moving. |
| DSMR P1 meter through a TCP bridge | `dsmr_p1_tcp` | Reverse-engineered | Reads the raw telegrams a Dutch or Belgian (Fluvius) meter sends on its P1 port (not an encrypted one, as in Luxembourg), as a bridge (P1-to-WiFi gateway, ser2net) passes them on over TCP; implemented from the published P1 companion standard (`1-0:1.7.0` minus `1-0:2.7.0`, CRC16 checked where the meter sends one). Read-only; needs the bridge's IP and port. Not confirmed on hardware. |
| Zendure Grid Meter via local HTTP | `zendure_grid_meter_http` | Reverse-engineered | Internal/discovery generic type. Reads `total_power` from the local `/properties/report` REST endpoint; no MQTT required. Works for both a Zendure D0 and a Smart Meter 3CT — they expose the same flat report. The shared reader is exercised by the automated test harness but not confirmed on maintainer hardware. Manual setup offers the concrete 3CT and D0 local-API entries below instead. |
| Zendure Smart Meter 3CT — Local API | `zendure_smartmeter_3ct_http` | Reverse-engineered | **Simplest connection for a 3CT** (local HTTP, no MQTT). Reads `total_power` from the local `/properties/report` endpoint; needs only `ip`. Shares the Zendure local-HTTP reader with the D0 local-API meter; not yet confirmed on maintainer hardware. |
| Zendure Smart Meter D0 — Local API | `zendure_smartmeter_d0_http` | Reverse-engineered | **Simplest connection for a D0** (local HTTP, no MQTT). Reads `total_power` from the local `/properties/report` endpoint; needs only `ip`. Shares the same Zendure local-HTTP reader as the 3CT — a manually added D0 is a distinct type and is never stored or shown as a 3CT; not yet confirmed on maintainer hardware. |
| Tasmota HTTP / SmartMeter reader | `tasmota_http` | Reverse-engineered | Requires URL/IP and `power_path`. Generic config-driven reader; not confirmed on maintainer hardware. |
| Tasmota reader for the encrypted customer interface (Austria, Switzerland) | `tasmota_http` | Reverse-engineered | A Tasmota SML reader that decrypts the meter with the grid operator's key (for example for the Iskra AM550, Siemens IM350/IM351 or Landis+Gyr E450, or a gPlugM); `power_path` for import and `export_path` for export, both in W. The key stays in the reader. Not confirmed on hardware. |
| Zendure Smart Meter D0 — Local MQTT | `zendure_smartmeter_d0` | Reverse-engineered | Optional alternative for a D0 already connected to a local broker. Subscribes to `Zendure/sensor/<SERIAL>/totalPower`; positive import, negative export. MQTT transport not confirmed on maintainer hardware. |
| Generic MQTT grid meter | `mqtt` | Reverse-engineered | Requires an existing broker, one topic, and a numeric or JSON power payload. Generic config-driven reader. |
| Linky (France) through a LiXee ZLinky_TIC and Zigbee2MQTT | `mqtt` | Reverse-engineered | The generic MQTT meter with `value_path` `apparent_power` and `export_value_path` `injected_v_a`, the names on the Zigbee2MQTT device page. The Linky reports apparent power in VA only, so a power factor below one reads as a little more import; export needs the Linky in standard mode with production on. Not confirmed on hardware. |
| ESPHome P1 reader (for example a SlimmeLezer) | `mqtt` | Reverse-engineered | The generic MQTT meter reading a template sensor the node publishes in W (power drawn minus power fed in); the configuration guide has the ESPHome snippet. Not confirmed on hardware. |
| Swiss smart meter reader in the CH-SMR format | `mqtt` | Reverse-engineered | The generic MQTT meter on `dt/<group>/<id_ims>/ds` with JSON Pointers `/meter/1.7.0` and `/meter/2.7.0` and `value_scale` 1000 (kW to W), as the VSE recommendation CH-SMR specifies. Which readers send it is not confirmed; not confirmed on hardware. |
| ESPHome DLMS reader (Austria, Switzerland) | `mqtt` | Reverse-engineered | ESPHome's `dlms_meter` component decrypts the customer interface on the node; a template sensor publishes `1.7.0` minus `2.7.0` in W over MQTT. Not confirmed on hardware. |
| E3/DC storage system (S10 family) | `e3dc_modbus` | Validated (S10 M4; other S10: Family-supported) | **Read-only**: reads the grid power at the E3/DC root power meter over local Modbus TCP, once per control cycle, and never writes to the E3/DC. The same E3/DC can also be shown as a read-only device (PV and its two strings, battery, inverter, grid). Validated on an S10 M4: the EMS reads its grid power, and its tile shows its power; the Admin network scan has not yet run against a real device. The E3/DC keeps regulating its own battery at the same grid point, so two controllers act on one value. Modbus TCP must be switched on at the device — see [configuration](../technical/configuration.md#e3dc-storage-system-via-modbus-tcp-e3dc_modbus). |
| SunSpec meter over Modbus TCP | `sunspec_modbus` | Reverse-engineered | **Read-only**: reads the total real power `W` of the first SunSpec meter model (201 to 204 with scale factor, 211 to 214 as float) a device serves at the configured unit ID, once per control cycle; implemented from the published SunSpec model definitions. Covers, for example, a Fronius Smart Meter through the Fronius inverter (unit ID 200), a Kostal Smart Energy Meter, a Kostal Plenticore G2/G3 (port 1502, unit ID 71, byte order set to SunSpec) or a SolarEdge inverter with its meter. Taken as positive when drawn from the grid; not confirmed on hardware, so check the sign once while exporting. |
| Huawei SUN2000 with DTSU666 meter | `huawei_sun2000_modbus` | Reverse-engineered | **Read-only** over Modbus TCP: register 37113 from Huawei's Modbus interface definitions, sign turned (Huawei counts feed-in positive), meter status 37100 checked. Needs Modbus TCP enabled by an installer; the SDongle serves one client at a time. Not confirmed on hardware. |
| Sungrow SH hybrid inverter with meter | `sungrow_sh_modbus` | Reverse-engineered | **Read-only** over Modbus TCP: input register 5601 from Sungrow's hybrid inverter protocol, valid only with the meter wired to the inverter. Not confirmed on hardware. |
| Carlo Gavazzi EM24-E1 | `carlo_gavazzi_em24_modbus` | Reverse-engineered | **Read-only** over Modbus TCP: register 0x0028 (W×10) from the EM24 Ethernet protocol. Not confirmed on hardware. |
| Victron GX grid meter | `victron_gx_modbus` | Reverse-engineered | **Read-only** over Modbus TCP at unit ID 100: registers 820 to 822 from Victron's GX register list, for a GX that already reads the grid meter. Not confirmed on hardware. |
| Circutor Wibeee | `wibeee_modbus` | Reverse-engineered | **Read-only** over Modbus TCP: register 6 from the Wibeee Modbus TCP specification, which does not state the sign's direction; check it once. Not confirmed on hardware. |
| smart-me Telstar | `smart_me_modbus` | Reverse-engineered | **Read-only** over Modbus TCP: register 0x2004 (mW) from smart-me's register sheet. smart-me asks for at most one request every 2 s; the EMS asks no sooner than 1.75 s, allowing for the control loop's jitter; the sheet does not state the sign's direction, so check it once. Not confirmed on hardware. |
| IAMMETER WEM3080T | `iammeter_wem3080t_modbus` | Reverse-engineered | **Read-only** over Modbus TCP: total active power at address 32 from IAMMETER's register map; it measures with clamps, so the sign follows how they face. Not confirmed on hardware. |
| Tibber Pulse IR — local bridge | `tibber_pulse_bridge` | Reverse-engineered, **experimental** | Reads the meter's SML telegram from the bridge's local web server, which has to be switched on permanently. No guaranteed support: the bridge answers slowly, delivers new values only every 2–3 s, now and then serves damaged telegrams, and Tibber can change its unofficial local interface with any firmware update. The SML decoding is tested against real telegrams of several meters; the bridge reader has not run against a real bridge. See [Tibber Pulse](tibber-pulse.md). If you can, choose another grid meter. |

### Grid meters by country

Which of the meters above fit where. Every entry reads locally; none needs a
cloud account to regulate. None is confirmed on hardware except the Shelly Pro
(see the status column above).

| Country | Grid meters that fit |
| --- | --- |
| Germany | Shelly, everHome EcoTracker, powerfox poweropti, a Tasmota IR reader (Hichi, bitShake), Zendure Smart Meter 3CT/D0, Tibber Pulse IR (experimental; another meter is the better choice), SunSpec (Fronius, Kostal, SolarEdge), Huawei, Sungrow, E3/DC, Victron GX, Carlo Gavazzi EM24, IAMMETER |
| Netherlands | HomeWizard P1 Meter, a DSMR P1 bridge over TCP, an ESPHome P1 reader (SlimmeLezer), Shelly, SunSpec, Huawei, Sungrow |
| Belgium | HomeWizard P1 Meter, a DSMR P1 bridge over TCP (Fluvius meters, P1 port opened in the Fluvius portal), an ESPHome P1 reader, Shelly, SunSpec, Huawei, Sungrow |
| Luxembourg | HomeWizard P1 Meter with the grid operator's key (the P1 port is encrypted, so a plain P1 bridge does not work), Shelly, SunSpec, Huawei, Sungrow |
| France | Linky through a ZLinky_TIC and Zigbee2MQTT, Shelly, SunSpec, Huawei, Sungrow |
| Austria | A Tasmota or ESPHome reader that decrypts the customer interface with the grid operator's key, HomeWizard P1 Meter (with the key; some grid operators' meters need its power adapter), SunSpec (Fronius), Huawei, Shelly |
| Switzerland | A CH-SMR reader over MQTT, a gPlugM or other Tasmota or ESPHome reader of the customer interface, smart-me Telstar, HomeWizard P1 Meter (where the grid operator has switched the port on), SunSpec, Shelly |
| Italy | Huawei with its DTSU666 (Chint) meter, Carlo Gavazzi EM24, Circutor Wibeee, SunSpec (Fronius), Shelly. Chain 2 in-home devices are not supported: by default they report a new power only when it changes by 10 % of the contracted power. |
| Spain | Circutor Wibeee, Huawei, Sungrow, SunSpec, Shelly |
| Poland | Huawei, Sungrow, SunSpec, Shelly. The grid operators' HAN port is not supported: reading it needs the grid operator's keys. |
| United Kingdom | Shelly, IAMMETER (three-phase WEM3080T only), Huawei, Sungrow, SunSpec. In-home displays such as the Glow, Octopus Home Mini or Loop are not supported: cloud-only or too slow. |
| Sweden | HomeWizard P1 Meter, Shelly, SunSpec, Huawei, Sungrow |

Two of these are generic, config-driven readers: **Tasmota HTTP** (`tasmota_http`,
you name the JSON `power_path`) and the **Generic MQTT grid meter** (`mqtt`, you
name the topic and payload format). They are the one exception to the rule that
EMS only reads hardware whose payload it knows: it cannot know theirs in advance,
so discovery never offers them and they are only ever added by hand.

Local HTTP is the recommended Zendure D0/3CT grid-meter connection: both models
provide `total_power` through `/properties/report`, so numeric `total_power`
alone makes the meter usable — no MQTT setup required. The Admin may label such a
meter **"Zendure Grid Meter via local HTTP"** without claiming a model when the
payload does not identify one reliably. (`meterType=2` / `protocolType=72` are
**not** treated as universally proven D0 identifiers, and the three
`a_/b_/c_aprt_power` phase fields are **not** reliable 3CT evidence — a D0 also
reports them.)

MQTT is an **optional alternative** for a D0 already connected to a local broker.
When both connection methods are available, EMS presents local HTTP as
recommended and MQTT as the alternative, and only **one** central grid meter may
be active. A D0 grid meter discovered on a broker reuses the named broker profile
via `broker_ref` (see [configuration](../technical/configuration.md)); the broker password
is never duplicated into the `grid_meter` block. MQTT here is a **grid meter
input** only — a read-only load signal. EMS never publishes over the grid-meter
MQTT client and does not control Zendure devices or inverters through it.

## External devices (read only)

Inverters, batteries and household consumers EMS does not control, read over
MQTT when something else — FHEM, ioBroker, Node-RED, a metered plug or a script —
publishes their values into this project's own namespace. The list is a whitelist: discovery offers, and EMS
reads, only the topic shapes below, because for anything else nobody can say
what the payload means. Topics are case-sensitive and must match exactly.
Publish retained, at least every 30 seconds, also when nothing changed. How to
set one up, with examples: [External devices over MQTT](external-devices.md); the
full payload rules, and why an external battery must not regulate itself to zero
against the same meter, are in the
[configuration reference](../technical/configuration.md#external-devices-over-mqtt-external_mqtt).

| Device | Topic | Payload | Status | Notes |
|---|---|---|---|---|
| External device | `ems-solarflow/<id>/inverterPower` | Watts, 0 or more | Reverse-engineered | Required: a device is found only once it reports this. AC power delivered to the house. |
| External device | `ems-solarflow/<id>/solarPower` | Watts, 0 or more | Reverse-engineered | Optional. PV power at the device's input. |
| External device | `ems-solarflow/<id>/solarPower1` | Watts, 0 or more | Reverse-engineered | Optional. PV power of input (string) 1. |
| External device | `ems-solarflow/<id>/solarPower2` | Watts, 0 or more | Reverse-engineered | Optional. PV power of input (string) 2. |
| External device | `ems-solarflow/<id>/solarPower3` | Watts, 0 or more | Reverse-engineered | Optional. PV power of input (string) 3. |
| External device | `ems-solarflow/<id>/solarPower4` | Watts, 0 or more | Reverse-engineered | Optional. PV power of input (string) 4. |
| External device | `ems-solarflow/<id>/batteryPower` | Watts, positive charging, negative discharging | Reverse-engineered | Optional. Negate a value whose source counts the other way round. |
| External device | `ems-solarflow/<id>/batterySoc` | Percent, 0 to 100 | Reverse-engineered | Optional. Without it the device counts as having no battery. |
| External device | `ems-solarflow/<id>/state` | JSON object with any of the keys above | Validated | All values at once. Validated with `inverterPower` and `solarPower` from a user's OpenDTU, published by the MQTT mapping; the battery keys, and mixing with the single topics, are Reverse-engineered. |
| External consumer | `ems-consumer/<id>/power` | Watts, 0 or more | Reverse-engineered | Required. What one consumer in the house draws: a washing machine, a heat pump, a metered plug. |
| External consumer | `ems-consumer/<id>/state` | JSON object `{"power": …}` | Reverse-engineered | The same value as a JSON object. |

Read only, never controlled. One user's installation reads the `state` topic
with `inverterPower` and `solarPower`, published by the MQTT mapping for an
OpenDTU. The other topics and keys have been read end to end against a real
broker in tests only.

An inverter an OpenDTU reads can also be read straight from the OpenDTU's own
web API, without a broker: a `devices[]` entry of type `opendtu_http` with the
OpenDTU's address and the inverter's serial
([configuration reference](../technical/configuration.md#inverter-read-by-an-opendtu-opendtu_http)).
It is **Reverse-engineered**: written from OpenDTU's
[web API documentation](https://www.opendtu.solar/firmware/web_api/) and a
user's sample answer, not yet confirmed on an installation.

An inverter an AhoyDTU 0.8 reads is read the same way from the AhoyDTU's web
API (`ahoydtu_http`,
[configuration reference](../technical/configuration.md#inverter-read-by-an-ahoydtu-ahoydtu_http)),
and an APsystems EZ1 microinverter from its own local API with Local Mode on
(`apsystems_ez1`,
[configuration reference](../technical/configuration.md#apsystems-ez1-apsystems_ez1)).
Both show the output and each PV input and are never controlled. Both are
**Reverse-engineered**: written from AhoyDTU's source (`RestApi.h`, 0.8.156)
and from the APsystems local API as an open client library uses it, not yet
confirmed on an installation. AhoyDTU 0.9 is not read yet.

A PV inverter that serves SunSpec models over Modbus TCP, such as a SolarEdge,
Fronius, KOSTAL or SMA inverter, can be read the same way: a `devices[]` entry of
type `sunspec_modbus` with its address, port and unit ID
([configuration reference](../technical/configuration.md#pv-inverter-read-over-sunspec-sunspec_modbus)).
It shows the inverter's output and PV, each MPPT input where the inverter lists
them, and is never controlled. It is **Reverse-engineered**: written from the
published SunSpec model definitions and SolarEdge's SunSpec technical note, not
yet confirmed on an installation.

A Huawei SUN2000 inverter, through its SDongle, and a Sungrow SG or SH
inverter, through its WiNet-S (`sungrow_modbus`; an SH's battery is not
read), and the PV of a Victron system, through its GX (`victron_gx_modbus`;
the system's battery is not read), are read over their makers' own Modbus register maps
(`huawei_sun2000_modbus`,
[configuration reference](../technical/configuration.md#pv-inverter-read-over-its-makers-modbus-map)):
their output, their PV and their first PV inputs, never controlled. They are
**Reverse-engineered**: written from the makers' register maps as open client
libraries read them, not yet confirmed on an installation.

A consumer is part of the house load the grid meter already measures. The
dashboard shows where that load goes and what each consumer cost
([Consumers](dashboard/consumers.md)); it never changes what EMS regulates.

A device that publishes in a format of its own reaches this namespace through
the built-in [MQTT mapping](admin/mqtt-mapping.md), on the optional built-in
broker or on a broker of your own. The live topics label Shelly (Gen1 and
Gen2+), Tasmota, OpenDTU and AhoyDTU devices they recognise; anything else is
mapped by hand. A mapped device is then read like any other external device
above. An OpenDTU mapped as an inverter is Validated by a user's report; the
other devices are tested against a real broker, not yet on an installation.

## Batteries of other makers (experimental)

| Device | Type | Status | Notes |
| --- | --- | --- | --- |
| Marstek Venus E, A, D, C | `marstek_venus` | Reverse-engineered | Over the Marstek Local API (UDP, switched on in the Marstek app). Read by default; controlled only with the entry's `write_output_limit` and `allow_marstek_control_writes`, which is **off by default**. The API document leaves the signs open; the EMS follows the community's reading. Status read every 60 s, as the battery is said to stop answering when asked more often; handed back to its own Auto mode whenever the EMS stops commanding it. Nobody has confirmed control on a real battery yet: a report helps. |
| Anker SOLIX Solarbank Max AC, Solarbank Max, XE AC, XE, Solarbank 4 E5000 Pro | `anker_solix` | Reverse-engineered | Over Modbus TCP (switched on in the Anker app), with the register map Anker publishes. Read by default; controlled only with the entry's `write_output_limit` and `allow_anker_control_writes`, which is **off by default**. The EMS switches the battery to third-party control and hands it back to the mode it found whenever it stops commanding it. The battery has no timeout of its own: if the EMS stops without handing it back, it keeps its last power until a charge limit. Nobody has confirmed it on a real battery yet: a report helps. |

## Optional Integrations

- InfluxDB analytics is optional.
- Native Python is supported for advanced/manual installs.
- A **second inverter or battery EMS does not control** can be shown and
  counted if it publishes into the project namespace — see
  [External devices](#external-devices-read-only) above. EMS reads its topics
  and never writes to it. This does not make the device controllable, and it is
  not a Zendure connection: EMS control still needs one of the transports below.

At least one supported Zendure connection — Local API, Local MQTT, or Zendure
cloud MQTT — must be available for EMS control. The Local API is recommended for
ZenSDK models because it is local, low-latency, and the only transport that also
does full device-state reconciliation. Do not run Zendure HEMS, smart-home
automations, MQTT writers, or any other controller in parallel if they write
Zendure `outputLimit`. EMS assumes exclusive write control over `outputLimit`
while active.

## Roadmap

- Broadening physical-hardware validation for MQTT output control. The control
  path is a normal per-device opt-in (see the generation table above); the
  roadmap is about confirming it on more Zendure firmware generations, not
  adding the feature.

## Not Supported / Not Yet Verified

- MQTT output control on the **Reverse-engineered** older Hub/Hyper generations,
  which the maintainer has not been able to confirm on physical hardware (the
  ZenSDK cloud-MQTT path is Validated on the 800 Pro 2, observed telemetry
  family `legacy_zendure_json_alt`). Only an exact supported model with a
  verified write protocol, a complete write route (product key and MQTT device
  ID), the per-device `write_output_limit` capability and an enabled transport
  write gate can publish. The scalar-telemetry path builds the identical publish
  topic but has not been confirmed on physical hardware either.
  Please report both successful and failed hardware tests (see below).
- Older MQTT-only Zendure devices without the local Zendure API / ZenSDK,
  unless the model is listed in the MQTT table above (Hub 1200/2000, Hyper
  2000, AIO 2400 carry a reverse-engineered MQTT control profile).
- Any Zendure model not listed above, unless your own tested setup confirms the
  local API behavior.
- Running EMS alongside another controller that writes Zendure `outputLimit`.

## Not Recommended

- using placeholder IPs or `YOUR_SN`
- starting unattended before diagnose and first-run validation
- assuming InfluxDB is required for the dashboard
- exposing the dashboard publicly without a reverse proxy/auth design

## Next step

- Most users: [Admin Console](admin-console.md)
- Installed with [Docker Bootstrap](docker-bootstrap.md) before v0.11.0: it is
  discontinued; move the installation to the Admin Console
- Development or source checkout: [Developer Setup](../developer/developer-setup.md)

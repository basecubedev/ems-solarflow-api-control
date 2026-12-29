# EMS SolarFlow Admin Console Technical Reference

This is the technical reference for the Admin Console. For a short user overview, see
[Admin Console](../user/admin-console.md); for the two guided flows, see
[Admin setup](../user/admin-setup.md) (Set up a new system) and
[Admin maintenance](../user/admin-maintenance.md) (an installed system); the
step-by-step guides are under [Admin Console guides](../user/admin/index.md).
This page documents the internals: the setup wizard, release and
build-identity gating, network discovery, deployment-capable Docker setup, and
security.

Admin sits next to EMS. It is **not** part of the control loop and does not
replace any EMS logic — EMS remains the source of truth. Admin covers device
discovery, config generation and apply, guided upgrades, deployment, and
backup/restore, all through EMS-owned tooling. Device discovery — finding
supported EMS devices on the local network and showing them in the EMS dashboard
style — is described in detail below.

> For normal users, use `install-admin-console.sh` (see
> [Admin setup](../user/admin-setup.md)); it runs the published image with
> no Git checkout. This page documents the technical/source and runtime behavior,
> including the local-build launcher `deploy/admin/start-admin-setup.sh`.

## Layout

The guided setup is a page without a place in the side menu: the assistant,
the Status page of an empty host and **Open the guided setup** on the **System**
page open it (see [Guided setup](../user/admin/guided-setup.md)). It is a
step-by-step wizard with a stepper and **five steps** — **01 System Build**,
**02 Devices**, **03 Settings**, **04 Prepare**, **05 Start EMS**. Only the
active step shows its full content; the stepper names each step and its state,
and a line under it says where you are (*Step 02 of 05 · Find your devices · 3
devices.*). **Devices** and **Settings** stay locked until the System Build
step reports its resources ready, and the server enforces that lock. This page
calls the first step the Release step, as the code does.

The panel, button and state names further down this page are the ones the
removed Classic console showed; the behaviour behind them is the same in the
console. Its names are in the
[guided setup](../user/admin/guided-setup.md#02--find-your-devices) and
[device management](../user/admin/device-management.md) guides; the ones this
page uses most map as follows:

| Classic (removed) | Console |
| --- | --- |
| **Run discovery** / **Run discovery again** | **Run the search** / **Search again** |
| **Scan networks** | **Scan the networks** |
| **Discovery sources** (priority, enabled, **Configure**) | **Search sources** (**Search order**, on or off, **Configure**) |
| **Discovery progress** | **Search progress** |
| **Detected networks / gateways** | **Networks and routers** |
| **Detected devices** | **Devices found** |
| The manual CIDR scan | **Scan one network** |
| **Automatic Zendure discovery** | **Automatic mDNS discovery** |
| Maintenance's **Add more devices** | **Search my network** on **Settings & devices** → **Devices** |
| **Active**, *In config* | **In the settings** |
| **Added to draft** | **Added to your changes** |
| **Use connection** | **Use this connection** |

### Release step: one paired System Build

The Release step selects **one System Build** — a matched Admin + EMS image pair
identified by matching revision, Build ID and channel (see
[System Build pairing](system-build-pairing.md) for the full identity model). In
the UI the catalogue is grouped **Stable**, **Rolling**, **Release candidate**
and **Development** (the `stable`, `latest`, `rc` and `development` channels
respectively, always in that order, with the names and the order of the
**Updates** page). Selecting a **Development** build is
itself the explicit decision — there is no separate acknowledgement checkbox.

For a current (paired) build the setup resources are **embedded** in the running
Admin image. They are verified against the build's manifest
(`resources_verified`) and imported into `data/admin/releases/<tag>/`
(`$EMS_ADMIN_DATA_DIR/releases/<tag>/`) **before any config** is written; Admin
never substitutes `main`-branch resources for a pinned build. If the running
Admin does not match the selected build it is aligned first
(**Update the Admin console**); a matching Admin continues straight to discovery. The
selection pointer is stored under
`$EMS_ADMIN_DATA_DIR/state/selected-release.json` and survives an Admin restart.

Admin Setup is a Docker-only path. Releases from `v0.8.0` onward are listed
when their setup resources are present; Step 1 then verifies the running
Admin's embedded resources for the selected build. Older releases are not
listed. Release candidates newer than the support floor stay selectable in
the **Release candidate** group with a not-stable warning.

The release list itself, and whether each release's setup resources are
present, come from the CI-published release catalogue
(`release-catalogue.json` on the `development-build-catalogue` branch, read over
the content CDN on every listing; a copy from the last day stands in only when
the CDN cannot be reached) -- see `docs/developer/ci-release.md`. The GitHub API
is asked only when that catalogue cannot be read, and a catalogue that cannot be
trusted counts as unreadable rather than as empty. The **Development** group
comes from the development-build catalogue (`development-builds.json` on the same
branch, with the same one-day copy) under the same rule: one that cannot be read
or trusted lists no development builds and the listing says so in its warnings,
and selecting a development build while it cannot be read is refused as not
verifiable rather than as a build the catalogue does not list. Only a readable
catalogue that names no installable build is an empty group. Guided Setup and
Guided Upgrade show every warning of the listing beside the selector, also when
a build is selectable, on a line of their own under the status line, so a
selection change, a Verify or a failure that rewrites the status leaves them in
place.

The synthetic `latest` option maps the rolling Docker channel to setup resources
from the repository's `main` branch. It is selectable when those resources can be
verified, but it is never treated as stable and never replaces the newest
supported stable release as the default. If stable resources cannot be found,
`latest` is the fallback for a setup; an upgrade never proposes it (see the
upgrade rule below).

The build-identity gate only applies to the **maintenance/upgrade** flow, which
requests the release list with `?flow=upgrade` (`list_releases(for_upgrade=True)`).
**Guided Setup** is a fresh install with no running build to protect, so it lists
releases without the gate (`for_upgrade=False`): every supported release
(`>= v0.8.0`) with available Docker resources is selectable. Only the
running-build comparison below is skipped for Setup — the `< v0.8.0` filter and
`latest`-first ordering are unchanged.

In the upgrade flow, release selection allows an upgrade or a rollback inside
the running release line; anything further back belongs to the Backup/Restore
flow. Only the patch may go backwards: inside one `major.minor` the two builds
read the same config schema and the same database — the SQLite store grows by
`CREATE TABLE IF NOT EXISTS` and `ADD COLUMN`, which an older build reads
without noticing, and `ems.config` refuses a `config_schema_version` it does not
know by name rather than misreading it — and a minor or major step down is where
those two statements stop holding. A rollback is `rollback_available`,
selectable, and never what the console proposes: the default is the newest
stable release that is neither the running build nor behind it, and an upgrade
proposes nothing else (owner 2026-11-13): without such a release nothing is
proposed and the reader chooses, the rolling `latest` included. The listing's
`running_rolling` says when the running build is the rolling channel, so the
Updates page can say why nothing is proposed there, and `running_build` names the
running build's commit, build serial and build time. The `latest` row carries
`build`, the rolling build the release catalogue names (its digest, commit, build
serial, build time and the release it was built past), or `null` without one.
That identity, not the local `latest` image, is the target `latest` is compared
with: the local tag is whatever was pulled last, so only the catalogue's digest
can say that the `latest` main has now is the build that runs, and then `latest`
is `already_current` and not selectable, as any release that runs. Only a
catalogue read for this listing decides that; one from the cache, which may be
a day old, still names the build but compares nothing, and where its build is
the running one `latest` carries no state at all. Without such a catalogue
`latest` stays selectable whatever the local image says and is never called
`already_current`. When the running EMS build can be inspected
(the running container's image, or the compose-declared image when it is stopped),
each target is compared by build identity rather than tag name alone, because
`latest` is a channel, not a version. In order: an identical image digest is
`already_current`; a `latest` **target** is a rolling channel switch and is always
`upgrade_available` (basis `channel`) unless it is that same image — it is never
blocked as older-than-running, and already current only as said above, so the
list never dead-ends when the running build is the newest stable; two comparable SemVer tags require the
target to be `>=` current, or a lower patch in the same `major.minor`
(`rollback_available`); any other lower target is `downgrade_blocked`, even if
its build serial is higher; when a running `latest` makes SemVer incomparable, the release it declares
places it on the version line and the same rollback policy applies -- a release
inside that line is `rollback_available`, selectable and never proposed; only a
running build that declares nothing falls back to the monotonic `build_serial`
(`upgrade_available` or `older_than_running_build`), and
where nothing at all could be proven the rolling channel is placed on the version
line instead. The running image places itself when it can: every published image
declares the newest release it descends from (`de.basecubedev.ems.contains_release`),
and that label is where a `latest` or a development build stands. Only without it
does the inference apply — `latest` is rebuilt from main after every release,
so once that build is through it sits at or above every published tag and
belongs to the line of the newest one. Whether the
running build *is* rolling is read off its channel label, not the compose tag: a
Guided Upgrade pins the compose image by digest, so a rolling install's compose
file does not end in `:latest`, and reading only that tag once left such an
install with no baseline and v0.7.0 proposed to an operator running a v0.8 build.
That placement is an inference and never overrules a digest or a build serial,
which are readings of the running image itself; and
when the target image is not local yet its identity cannot be settled from the
listing alone, so it is `identity_unknown`. Every listing and every preparation
reads the running container and the images again: nothing read for one answers
the next, so a target pulled since is placed by the image Docker holds now, and
`latest` by the catalogue that listing read, or without one read now by the
local image as before, though never as `already_current` and never as newer
than the build a cached catalogue names as the running one. Each release carries its
`upgrade_state`. Proven non-upgrades (`older_than_running_build`,
`downgrade_blocked`, `already_current`) are non-selectable with a short reason
(`latest` only as above). A release whose setup resources could not be
*verified* stays selectable and says so; only a release whose resources are
known to be missing drops out. The check is an unauthenticated GitHub call made
once per eligible tag, so treating its failure as a missing release emptied the
catalogue down to whatever had already been downloaded. An `identity_unknown` target stays selectable:
preparation and Guided Upgrade pull the target image and re-inspect its labels,
then refuse it only if it is genuinely older or still unverifiable — so the guard
lives in the backend, not only the UI, and a not-yet-local stable target is not
blocked prematurely.

When both sides lack a `build_serial` (Docker cannot be asked, or the baseline
came only from Compose or known-good) but carry comparable supported SemVer
tags, the SemVer comparison is authoritative on its own: `v0.8.0 -> v0.8.1` is a
normal upgrade (still `upgrade_available`), `v0.8.1 -> v0.8.0` is
`rollback_available`, `v0.9.0 -> v0.8.1` is `downgrade_blocked`,
and each such upgrade carries an `upgrade_warning` noting the SemVer fallback.
Only the unprovable case — a running `latest` whose build cannot be ordered
against an unlabeled stable — stays `identity_unknown` and blocked, and build
identity remains preferred whenever the labels are present.

The Admin does not duplicate installer behavior: the cached files are the same
Docker install and Compose resources shipped in normal EMS releases. This step
does not run either installer, start Docker, or write `config.json`. The cached
template is validated, exposed read-only at `GET /api/setup/config-template`,
and used by the Config step as the draft base. The
`POST /api/setup/config-preview` endpoint accepts the browser's selected-device
draft and returns a generated config plus structured validation. The same draft
can be downloaded through `POST /api/setup/config/download` — only as an
encrypted config backup (`ems-config-manual-….tar.gz.enc`, `config/config.json`
alone, encrypted like `emsctl backup create --password`) with a `password` of at
least 8 characters in the request, refused with `download_password_required`
otherwise, because a config carries API keys and broker passwords — or saved atomically
to the fixed Admin-managed `generated/config.json` path through
`POST /api/setup/config/write`. Saving to `generated/config.json` never targets
an EMS runtime config and requires explicit confirmation before replacing an
existing generated file.

Selected Zendure MQTT proposals are not trusted by content: the browser submits
a stable proposal `id` (and its `broker_ref`) that the backend resolves back to
the full proposal held in current discovery state. Serial, device id, product
key, broker identity, topic family, capabilities, observed topics and connection
metadata (TLS mode, `tls_insecure`, non-secret `credentials_ref`) all come from
that stored proposal — a mutable discovery value the browser echoes is
**ignored**, not trusted, so a stable selection never fails merely because it
carries a stale value after enrichment. The browser may only add its own
selection state (`replace_grid_meter`). A selection still fails closed on an
unknown or ambiguous `id`, a forged opaque identity token, a mismatched
broker/account scope, or a `target`-type mismatch that would select a different
workflow — and, in Maintenance, on a missing `id` where the entry would replace a
stored device's connection (see
[Reversible connection switching](#connection-candidate-states)). Each locally
discovered broker gets a deterministic, endpoint-derived `local_mqtt_<slug>_<hash>`
`broker_ref` that stays stable whether the broker is discovered alone or
alongside others; two brokers that share a broker id but differ in host/port/TLS
are never merged onto one profile.

The explicit `POST /api/setup/config/apply` action is the one path that does
write the real EMS config. It resolves the target through the shared install
context (`<EMS_INSTALL_DIR>/config/config.json` for a standard Docker-first
layout, never `/app/config/config.json` when `EMS_INSTALL_DIR` is available),
validates the generated config, backs up any existing config to
`data/admin/backups/config/config-before-admin-apply-YYYYMMDD-HHMMSS.json`, then
writes atomically. Fresh installs create `config/config.json` without a backup;
existing installs are always preserved as a backup before being replaced. Apply
writes `config.json` and, beside the runtime state, the request that the next
EMS start rebuild it from that config (`data/runtime-state.json.reset-requested`,
left before the config so failing to leave it changes nothing); it never moves
`data/`, `docker-compose.yml`, or runtime databases. Preview stays
non-destructive.

Verified discovered devices replace only the template's `devices` and
`grid_meter` values; all other release-specific defaults remain intact. The
planned image reference is shown, but pulling it remains part of the later
Deployment step.

If a concrete active or prepared image tag is found, older releases are
disabled. Downgrades remain intentionally unsupported. A moving `latest` image
tag is not treated as a concrete installed version.

Discovery is deferred until the Devices step is first opened and then runs once
per session (mDNS keeps polling on its own). The global discovery context —
**Detected networks / gateways** (compact) and **Discovery progress** — sits in
the main discovery area, above the unified **Detected devices** list. Source
detail sections (Local API results, manual CIDR scan, mDNS controls, ignored
devices, Local MQTT, Zendure MQTT, config preview) live in collapsed details
under **Details** so the page stays short. **Diagnostics / Advanced** exposes the
Deployment and System panels; only in-UI Network / WiFi editing remains a
placeholder for a later phase.

## Discovery capabilities

- Serves a small local admin web UI (stdlib `http.server`, vanilla JS).
- Suggests detected private/local networks so you can start a scan without
  knowing your CIDR (see [Network suggestions](#network-suggestions)).
- Optionally probes common home-router gateway IPs so a routed VLAN/subnet can
  be suggested for a scan (see [Gateway candidate probe](#gateway-candidate-probe)).
- Runs live mDNS discovery for Zendure `_http._tcp` and `_zendure._tcp`
  services in the background and merges verified devices into the list (see
  [Live mDNS discovery](#live-mdns-discovery)).
- Discovers MQTT broker candidates through `_mqtt._tcp` mDNS and automatic TCP
  probes on ports 1883 and 8883 whenever the user starts a network scan, and on
  refresh lists read-only Zendure hardware candidates seen per reachable broker
  (see [Local MQTT discovery](#local-mqtt-discovery)).
- Optionally discovers real hardware through the encrypted Zendure **cloud** MQTT
  broker using a saved Zendure API key or deviceList token — the discovery
  pass is read-only and TLS-only, and the discovered devices join the same
  trusted proposal set as local candidates, so Setup and Maintenance can apply them (see
  [Zendure MQTT discovery (cloud)](#zendure-mqtt-discovery-cloud)).
- Lets the operator enable/disable each discovery source and set the source
  **priority**, then presents one **unified detected-devices** list that
  deduplicates a device found through multiple sources (see
  [Discovery preparation and unified results](#discovery-preparation-and-unified-results)).
- Scans a manually entered private CIDR range (e.g. `192.168.178.0/24`).
- Probes known local HTTP device APIs and classifies responses:
  - Zendure local HTTP device — `GET /properties/report` → role `inverter`;
    a product the hardware catalogue (`ems/mqtt_control/zendure_profiles.py`)
    knows is named *Zendure <model name>* and carries the catalogue's
    `energy_class` (`pv_battery` or `battery_only`); any other product keeps
    *Zendure <product>* and no class
  - Shelly Pro / Gen2 meter — `GET /rpc/Shelly.GetStatus` → role `grid_meter`
  - Shelly 3EM Gen1 meter — `GET /status` → role `grid_meter`
  - everHome EcoTracker — `GET /v1/json` → role `grid_meter`
  - OpenDTU — `GET /api/livedata/status` without a login → role
    `read_only_device`, family `opendtu_http`, one candidate for each inverter
    the answer lists, named as the OpenDTU names it and carrying its serial.
    Only an answer that lists `inverters` beside the OpenDTU's own `total`
    makes candidates, read by `ems.opendtu_http.listed_inverters` beside the
    EMS's own reader of that answer. An inverter whose serial the EMS
    would refuse (4 to 20 letters or digits) is left out, and an OpenDTU that
    lists none, or answers `401` because its read-only access is off, is no
    candidate. The role is never `inverter`, which names a Zendure the EMS
    controls over its local API, so Setup lists it as read only and does not
    take it. Each inverter is an observation of its own, told apart by its
    serial although they share the OpenDTU's address. Maintenance offers each
    inverter as *Add as read-only device*, which adds an `opendtu_http` entry
    with the address and the serial. A saved entry with a serial is the
    inverter of that serial wherever it answers: at another IPv4 address or
    port than the entry names it is *Address changed*, *Take the new address*
    moves the entry there (a host name kept, a port of 80 left unset), and it
    is never added twice; of two entries for one serial the one at the find's
    address is the found one. An entry without a serial is the inverter at its
    IPv4 address only while that OpenDTU reads it alone, as the EMS then needs
    it to; while it reads several, the entry is *Not usable* and asks for its
    serial. One that names its OpenDTU by host name and has no serial names no
    find, since a host name cannot be held against an address: each new
    inverter then asks whether it is that entry's, rather than being added
    twice unnoticed. A saved entry at a private IPv4 address on port 80 that no
    find names where it answers is *Not found*.
  - AhoyDTU — `GET /api/inverter/list`, which AhoyDTU 0.8 answers without a
    login → role `read_only_device`, family `ahoydtu_http`, one candidate for
    each inverter it lists switched on, named as the AhoyDTU names it and
    carrying its serial. Only an answer that lists `inverter` beside
    `max_num_inverters` makes candidates (`ems.ahoydtu_http.listed_inverters`).
    Everything else is as for an OpenDTU: the serial rule, one observation per
    inverter, *Add as read-only device* adding an `ahoydtu_http` entry, and
    the matching of saved entries by serial or, without one, by address.
  - APsystems EZ1 — `GET /getDeviceInfo` on port 8050, which the EZ1 answers
    with Local Mode on → role `read_only_device`, family `apsystems_ez1`, with
    its serial (`deviceId`) and firmware (`devVer`, which must start with
    `EZ1`). *Add as read-only device* adds an `apsystems_ez1` entry with the
    address. A saved entry is the find at its address and port. The EZ1 is
    powered by its panels and does not answer at night, so a saved one the
    search does not find is never marked *Not found*.
  - Huawei SUN2000 — after the SunSpec probe, one connection to port 502
    reads unit ID 1, as an SDongle serves the inverter: a model name at
    holding register 30000 that starts with `SUN2000` → role
    `read_only_device`, family `huawei_sun2000_modbus`, named *Huawei <model>*,
    with the serial at 30015 and the port and unit ID. A saved entry is the
    find at its address, port and unit ID; one the search does not find is
    never marked *Not found*, as an SDongle may need longer to answer than the
    scan waits. A port 502 that takes no connection is not asked again by
    the maker probes after it in the same search of that address; the next
    search asks it anew.
  - Sungrow — after the Huawei probe, one connection to port 502 reads unit
    ID 1: a device type code at input register 5000 that Sungrow lists for
    an SG or an SH model and a printable serial at 4990 → role
    `read_only_device`, family `sungrow_modbus`, named *Sungrow SH* or
    *Sungrow SG* by that list, with the serial, port and unit ID; matched
    to saved entries as a Huawei is.
  - Victron GX — after the Sungrow probe, one connection to port 502 reads
    unit ID 100, the GX's system service: a serial of letters and digits at
    holding register 800 → role `read_only_device`, family
    `victron_gx_modbus`, named *Victron GX*; matched as a Huawei is. Modbus
    TCP has to be switched on in the GX.
  - Marstek Venus — after the HTTP probes and before the Modbus ones, one UDP request
    `Marstek.GetDevice` to port 30000 over a connected socket (a host that
    refuses answers at once, a silent one costs at most one second): a
    `result.device` that starts with `Venus` → role `read_only_device`,
    family `marstek_venus`, named *Marstek <device>*, with its Bluetooth MAC
    as the serial. *Add as read-only device* adds a `marstek_venus` entry that
    is read only; its card's control switch, together with
    `system.allow_marstek_control_writes`, lets the EMS control it. A saved
    entry is the find at its address and port. The Local API has to be
    switched on in the Marstek app.
  - Anker SOLIX — right after Marstek and before the other Modbus probes, one
    connection to port 502 at unit ID 1 reads the serial number (input
    register 10100) with the read-only client: a product code the EMS knows
    (Solarbank Max AC, Solarbank Max, XE AC, XE, Solarbank 4 E5000 Pro) → role
    `read_only_device`, family `anker_solix`, named *Anker SOLIX <model>*, with
    the serial number. *Add as read-only device* adds an `anker_solix` entry
    that is read only; its card's control switch, together with
    `system.allow_anker_control_writes`, lets the EMS control it. A saved
    entry is the find at its address and port. Modbus TCP has to be switched
    on in the Anker app.
  - HomeWizard P1 Meter — one TLS handshake on port 443, no HTTP request: a
    certificate HomeWizard's Appliance Access CA issued for
    `appliance/p1dongle/<serial>` → role `grid_meter`, family `homewizard_p1`,
    with that serial; another HomeWizard product or any other certificate is
    no candidate. The connect waits the scan's timeout; the handshake on a port
    that answered may take up to 3 s, because a small device's TLS handshake
    can take longer than the scan's timeout. The meter still has to be paired
    (its button pressed) in the hardware step: the setup preview stays not
    ready until it is, see [HomeWizard pairing](#homewizard-p1-meter-pairing).
  - Tibber Pulse bridge (experimental) — `GET /nodes.json` without a login →
    role `grid_meter`, family `tibber_pulse_bridge`. Only a `401` whose body
    carries the bridge's refusal text (`Username/Password Authentication
    Failed.`) or whose Basic challenge names Tibber or Homevolt makes a
    candidate; any other login page is no candidate. The start page is no
    sign: a bridge with recent firmware serves it without a login and refuses
    only its node list, with the realm `Access Homevolt default admin:QR-CODE`. Only the first 2 KiB of a 401 are read, and nothing of any
    other answer. The connect timeout is the scan's; the read timeout is at
    least 2.5 s, because a bridge often needs more than a second to answer.
    On a candidate, and only there, the scan worker that found it tries the
    saved bridge passwords (below) against `/nodes.json` with HTTP Basic user
    `admin`, through the EMS's own bridge reader
    (`ems.tibber_pulse.TibberPulseBridge`); they are read once per scan, and
    only when a bridge is found. The first one the bridge accepts becomes the
    candidate's `credentials_ref`, its lowest reading head numbered 1–255 the
    `node_id` (the head's EUI is not the bridge's serial, so the candidate
    stays keyed by its address across scans), and
    `/test.json` names the firmware. A bridge no saved password opens stays a
    candidate that still needs one (`missing_config_fields`
    `grid_meter.credentials_ref`). Only a 200 proves the bridge took a
    password: one whose `/nodes.json` is no JSON keeps it and still needs its
    node (`grid_meter.node_id`). A server error (5xx) ends the attempt without
    a password, since the bridge answers a wrong login with 401 and hangs under
    load; any other answer, a 404 among them, tries the next password. The refusal text and the Homevolt
    challenge come from one capture each (marq24/ha-tibber-pulse-local#111,
    issue #341); a bridge whose firmware answers differently is not found and
    is added by hand.
- Reads the E3/DC magic word over Modbus TCP (port 502, unit ID 1, register
  40001) and offers a host that answers `0xE3DC` as an E3/DC storage system →
  role `grid_meter`, family `e3dc_modbus`, with its model, serial and firmware
  from the identification block. Any other answer — another Modbus device, an
  E3/DC in SunSpec mode, a refusal — is no candidate. The probe uses the EMS's
  own read-only client and the same magic-word detection as the control loop,
  runs after the HTTP probes, costs one TCP connect per host and stops at the
  first transport error, so a closed port or a silent service costs at most one
  timeout. Setup takes the candidate as grid meter, which also shows it as a
  read-only device; Maintenance offers both roles as separate review rows
  (*Add as grid meter*, *Add as read-only device*) and reports a saved
  read-only E3/DC on the probed endpoint (port 502, unit ID 1) that the scan
  did not find as *Not found*.
- Looks for SunSpec models over Modbus TCP, after the E3/DC probe, on port 502
  and, where 502 finds nothing, on port 1502, where SolarEdge and KOSTAL
  inverters often answer. One connection per group of unit IDs tries the
  units these devices are commonly served at: on 502 1, 200 (a Fronius
  inverter's primary Smart Meter) and 71 (a Kostal Smart Energy Meter), then,
  when they serve nothing, 126 on a connection of its own, where an SMA
  inverter serves SunSpec and may leave the other units unanswered; on 1502 1
  and 71 (a KOSTAL Plenticore). It finds the `SunS` marker at register 40000, 0 or 50000
  and follows each unit's model chain:
  - a meter model (201 to 204, 211 to 214) → role `grid_meter`, family
    `sunspec_modbus`, named by the device's SunSpec common model (for example
    *Fronius Smart Meter 63A*) and carrying the unit ID it answered at, which
    Setup and Maintenance take into `grid_meter.unit_id`. Only the first unit
    with a meter is offered, and the walk stops there;
  - an inverter model (101 to 103, 111 to 113) → role `read_only_device`,
    family `sunspec_modbus`, device type `sunspec_inverter`, named by its
    common model and carrying its port and unit ID. Maintenance offers it as
    *Add as read-only device*, which adds a `sunspec_modbus` entry named by
    its maker; a SolarEdge with its meter is therefore offered twice, as the
    grid meter and as the read-only inverter. A saved entry at port 502 and
    unit ID 1, which the scan asks every host it reaches, that the scan did not
    find shows as *Not found*; one elsewhere is not judged.
  A unit that answers with a Modbus exception or with neither model is
  skipped, and so is one that serves the chain and common model a unit before
  it served, as a device that answers every unit ID alike does. A transport
  error, a unit that stays silent among them, ends the walk on that port, so a
  closed port costs one timeout; a unit that stops answering while its common
  model is read is left out, as before. Only reads are sent. A SolarEdge the
  EMS already reads may refuse the scan's own connection, and is then not
  found.
  A KOSTAL Plenticore that stays silent at unit ID 1 is not reached at 71 and
  is added by hand.
- A DSMR P1 bridge and a Linky read through Zigbee2MQTT are not found by the
  scan: P1 bridges share no port and only send when connected, and the Linky
  is a JSON message on an MQTT topic. Both are added by hand.
- Shows each device with IP, API family/type, suggested role, serial (or
  `missing`), confidence, and config readiness.

## Discovery preparation and unified results

The Devices step opens with a **Discovery preparation** panel, then the global
**Detected networks / gateways** and **Discovery progress** sections, then the
unified **Detected devices** panel, all above the source-specific detail sections
grouped under **Details**.

Preparation is setup orchestration — it never creates an EMS runtime fallback
and never writes the safety-critical `config/config.json`. Its **non-secret**
state (priority, per-source enable flags, local API scan ranges/manual hosts, and
the endpoint-independent local MQTT discovery credential pool references)
persists in the EMS config area, `config/discovery-connections.json`
(`admin/discovery_connections.py`), so a later EMS runtime can read it. A legacy
Admin-local `<admin-data>/state/discovery-preparation.json` is migrated in on
first read.

```json
{
  "priority": ["local_api", "local_mqtt", "zendure_mqtt"],
  "local_api": {"enabled": true, "scan_ranges": [], "manual_hosts": []},
  "local_mqtt": {
    "enabled": true,
    "credential_refs": ["home-broker", "mosquitto"]
  },
  "zendure_mqtt": {"enabled": true, "token_ref": "zendure-cloud"},
  "tibber_bridge": {"credential_refs": ["basement"]}
}
```

The unified search result carries a found bridge's `credentials_ref` and
`node_id` (`CONFIG_HINT_KEYS` in `admin/discovery_unify.py`); no other device
gets those keys.

`tibber_bridge.credential_refs` names the saved Tibber bridge passwords, each a
`bridge-<ref>.json` record in `config/secrets/`. One record serves the scan and
the runtime: a Tibber grid meter names it by `grid_meter.credentials_ref`, and
the EMS reads it itself (`ems.mqtt_credentials.FileBridgePasswordResolver`).
Only the bridge-password routes change that list; the general connections save
leaves it as it is. Setup and Maintenance refuse a Tibber meter whose password is not saved
(`grid_meter_bridge_password_missing`) or no longer decrypts
(`grid_meter_bridge_password_unreadable`). A label that differs from the
saved one only in letter case replaces that password.

Discovery holds no broker-specific connection config (host/port/TLS/user): it
scans for endpoints and tries anonymous plus every pooled credential against
them. Broker-specific connection config, if ever needed, belongs to the later
Config step. A legacy `local_mqtt.brokers` list is still tolerated on read for
backward compatibility, but the Discovery flow neither creates nor manages it.

**Secrets are stored separately**, encrypted at rest, under `config/secrets/`
(`admin/credential_store.py`): the Zendure Cloud token
(`zendure-cloud.json`), each discovery credential's username/password in its own
namespace (`mqtt-discovery-<id>.json`, separate from any legacy per-broker
`mqtt-<id>.json`), and the Fernet key (`.secret-key`), all `0600`
best-effort. `config/discovery-connections.json` holds only references
(`credential_refs`, `token_ref`), never a raw token or password. Config backups carry the
key, every record and `discovery-connections.json`; a restore decides the
records together with the key they decrypt with
([backup-restore.md](backup-restore.md#what-do-the-restore-questions-mean)).

- **Priority** is edited with up/down buttons and is always stored as a full
  permutation of the three sources (unknown/duplicate entries are dropped and
  missing sources appended in default order). The default order is `local_api`,
  `local_mqtt`, `zendure_mqtt`.
- **Enabled** flags gate whether a source contributes to the unified list.
  Disabled sources stay listed (visually marked) and keep their own detail panel.
- Each source row has a **Configure** action that opens the matching detail
  panel (Local API results, Local MQTT, or Zendure MQTT) where credentials live.
  Credentials/tokens themselves stay in their own stores and are never mirrored
  into the preparation file.

The **unified list** (`admin/discovery_unify.py`) groups per-source candidates by
identity and picks a source strictly by the configured priority:

- Strong identity is `serial_number` (case-insensitive); a device found via
  several sources collapses into one card with `id: "serial:<serial>"`,
  `confidence: "high"`, and a `Selected by priority` label. The Config step
  reconciles the same per-serial identity: the priority-selected transport
  becomes the configured one (a manual transport choice overrides priority and
  survives later rescans), so exactly one transport is written per serial.
- When no serial is known, a candidate keeps a per-source weak identity and is
  **never** merged with another weak candidate (`confidence: "low"`).
- A device of the external hardware catalog never has a serial: its card is an
  inverter named by its device id, marked `read_only`, and shown as **Read
  only** rather than as low confidence. The overview never adds it; **Add
  inverter** in the Config step does.
- Every original candidate is preserved: the unified card lists all contributing
  sources, and the source detail panels still show every broker-specific
  candidate (the same serial seen on two local brokers keeps both broker rows).

API:

- `POST /api/setup/device-plan` — the Setup identity and planning boundary
  (`admin/setup_planner.py`). Read-only. The request carries `state` (what the
  browser persisted, treated as lookup hints), `candidates` (handles into the
  server's *own* current discovery view: `{observation_id, observation_ref}` and
  `{id}`), and `confirmed_switches`/`declined_switches` (operator answers). It
  never carries candidate bodies, identity evidence or trust flags — those are
  ignored, and a handle that no longer resolves is reported in
  `unresolved_references` and produces no operation.

  The response carries issued ids for every entry, one connection per physical
  device, the *executable* `operations` (drop/select/adopt), the
  `proposed_operations` plus `confirmations` for a switch that needs an explicit
  answer, `generation` (the candidate set it was planned over) and `plan_id`
  (mutation authority for Config Preview). Identity, conflict, capability and
  replacement are decided here; the browser only renders and applies.

  The stored draft entries are rehydrated on the same call, fail-closed: a hint
  that matches exactly one trusted candidate inherits its issued ids, and one
  that matches none or several stays unresolved, keeps its values and is
  reported per entry as `legacy_match` plus a warning. A physical dismissal
  counts only as an issued `opaque:v1:` token.
- `GET /api/discovery/preparation` — current priority + enabled flags.
- `POST /api/discovery/preparation` — save priority/enabled (normalized; returns
  the stored payload). No secrets are accepted or echoed.
- `POST /api/discovery/run` — aggregate the already-collected per-source state
  into `{priority, sources, devices, details}` selected by priority. Without a
  body (or with `{"refresh": false}`) it is read-only: it never starts a new
  network scan. With `{"refresh": true}` (the fresh-install **Run discovery**
  action, orchestrated by `admin/discovery_run.py`) every *enabled* source is
  refreshed exactly once first — concurrently, and one failing source only adds
  a redaction-safe warning instead of discarding the other sources' results —
  and the payload additionally carries `refresh` (`status`:
  `ok`/`partial`/`failed` plus per-source `{ok, error, message}`) and
  `warnings`. Selection priority is applied only after every refresh has
  finished, so completion order can never override it. Neither variant ever
  writes `config.json`.
- `GET /api/discovery/connections` — redaction-safe connections state: priority,
  enable flags, local API ranges, the local MQTT discovery credential pool (each
  with `username_configured`/`password_configured`/`credentials_encrypted`), and
  Zendure `token_saved`. Never a raw token or password.
- `GET /api/discovery/connections/mqtt-credentials` — list the redacted discovery
  credential pool.
- `POST /api/discovery/connections/mqtt-credentials` — add/update a pooled
  discovery credential (`{id?, label, username, password}`); the `username`/
  `password` is stored in `config/secrets/` and only its `credential_ref` is
  persisted. `label` is required (or derived from `id`).
- `GET /api/discovery/connections/bridge-passwords` — the saved Tibber bridge
  passwords by name (`id`, `label`, `saved`, `encrypted`), never a password.
- `POST /api/discovery/connections/bridge-passwords` — save one from
  `{"label", "password"}`; the reference is derived from the label. Saving
  under the same label replaces that password; a label that maps to another
  saved password's reference is refused (`409 bridge_password_name_taken`), one
  without a letter or digit or too long for a reference too
  (`400 bridge_password_name_invalid`), and a password with characters an HTTP
  login cannot carry (outside Latin-1) as well (`400 bridge_password_invalid`).
- `DELETE /api/discovery/connections/bridge-passwords/<id>` — remove one;
  `<id>` must be a reference exactly as listed, anything else answers 404;
  `409 bridge_password_in_use` while the saved config's grid meter is a Tibber
  meter that names it, or while the saved config cannot be read;
  `500 store_failed`, with the password still listed, when its file cannot be
  removed.
- `DELETE /api/discovery/connections/mqtt-credentials/<id>` — remove one credential
  ref and forget its stored secret; other credentials are untouched.
- The per-broker connection entries of earlier releases are read where they
  are stored. The routes that added and deleted one entry ended with v0.11.0;
  `POST /api/discovery/preparation` still saves the list as a whole.

## HomeWizard P1 Meter pairing

A HomeWizard P1 Meter answers its local API v2 only with a token it hands out
after its button was pressed. `POST /api/grid-meter/homewizard-p1/pair` with
`{"ip": "<address>", "port": <optional, 443>, "pairing_name": <optional>}`
makes one attempt, behind the signed-in session and its CSRF token like every
other write. The name comes from the installation's `config.json`
(`grid_meter.pairing_name`, else the first a meter kept switched off in
`grid_meter_alternatives` holds), not from the browser, so pairing again replaces
only this installation's own pairing. Before the config holds one, a name of
this project's own form (`local/ems_solarflow#` and six hex digits) that the
console made up earlier in the same draft is reused; anything else gets a new
name, so the browser can never pair under another application's name:

| Answer | Meaning |
| --- | --- |
| `{"state": "waiting"}` | the button was not pressed yet; ask again |
| `{"state": "paired", "serial": "…", "token": "…", "pairing_name": "…"}` | the meter granted a token to that name |
| `{"state": "failed", "reason": "…", "message": "…"}` | `unreachable`, `not_a_p1_meter`, `no_room`, `http_status` or `invalid_answer` |
| HTTP 400 `{"error": "…"}` | no IP address, or one outside the private, link-local and loopback ranges the scan may reach |

The connection trusts HomeWizard's Appliance Access CA alone. The route stores
nothing: the Modern console asks every two seconds for up to a minute and puts
serial, token and name into the editor's draft (the device editor in Settings, the
grid meter card in Guided Setup). They reach `config.json` only through a
checked and saved preview, and both workflows refuse a `homewizard_p1` meter
without them (`grid_meter_homewizard_p1_unpaired`), as the EMS would. Every
browser view shows `has_token`, never the token; the tab's storage keeps a new
pairing in memory only. Pairing again asks first, because the meter refuses the
stored token as soon as it hands out a new one, and setup drops a pairing when
the grid meter's type or address changes.

## Maintenance discovery sources

The Maintenance editor's **Add more devices** row reuses the same discovery
services with source parity but without the preparation UI: **Start
discovery** refreshes mDNS, scans recommended networks, re-listens on known
local MQTT brokers (`POST /api/discovery/mqtt-brokers/refresh`, anonymous plus
the pooled credentials) and — only when `GET
/api/discovery/zendure-cloud-mqtt/settings` reports `token_saved` — refreshes
the cloud source (`POST /api/discovery/zendure-cloud-mqtt/refresh`), then
reads the combined `GET /api/discovery/mqtt-proposals`. There is no
priority/enable editing and no per-source detail list in Maintenance; all
results flow into the one review card list. Each source is its own progress
work unit, and a failing source only marks its unit failed — the draft and the
other sources' results are untouched.

The review is transport-aware around one authoritative backend identity. A
trusted physical serial is primary across transports. A physical serial is
compared **case-insensitively** (the shared serial rule); a device id and product
key are MQTT topic segments and so are compared **case-sensitively** —
`iot/PK/DEV/…` and `iot/pk/dev/…` are distinct write addresses and never
collapse. Without a serial, an MQTT observation carries two scoped identities: a
**stable device anchor** (transport/source + broker or account scope + device
route ID) and — only when a product key is known — a **precise route** that
additionally pins the product key (the exact write address
`iot/<productKey>/<deviceId>/…`). The anchor is deliberately coarse and stable:
it does **not** change when the product key or topic family is later enriched, so
a stored selection, its remembered name and its dismissal survive that
enrichment, and the Cloud selection id is derived from the anchor token (never
the mutable route token). An external catalog device's anchor names its catalog
family in place of the transport, so it never shares an identity or a
connection with a Zendure device that carries the same id on the same broker.

Physical identity and writable-route ambiguity are separate answers. The precise
route is what detects conflicts and addresses writes: two serial-less
observations that share one device anchor but carry two different **known**
product keys are two distinct routes and never merge — each stays a separate,
control-blocked proposal (`identity_route_product_conflict`) whose browser token
is its precise-route token (the shared anchor is withheld) so the routes never
share a browser identity, and a missing-product observation of such a contested
device never bridges the two routes. When a shared physical serial ties the
observations together they remain **one** physical inverter (one proposal, one
card), but if that inverter carries more than one precise route the write address
is ambiguous, so output control is blocked (`identity_route_product_conflict`)
and no product key is pinned into the writable config. Local API uses its endpoint only as a final fallback. Fresh Setup
groups physical inverters as connected identity components (union-find), so a
bridging observation merges every group it transitively connects, while two
different serials never merge — not directly and not through a bridge. The
backend derives a keyed, non-reversible `physical_identity_token` for browser
equality. Raw Cloud route IDs and full product/device topics are masked before
browser/support exposure, and JavaScript never regenerates scoped route identity
from those masked fields. The token is
helper metadata, not config source-of-truth; rotating its Admin-local key changes
tokens, while authoritative config identity remains intact. The 32-byte HMAC key
is stored at `$EMS_ADMIN_DATA_DIR/state/.device-identity-key` (normally
`/data/state/.device-identity-key` in the Admin container); the state directory is
restricted to mode `0700` and the key to `0600` on POSIX systems. A missing key is
created atomically. An unreadable or invalid key, or permissions that cannot be
enforced, fails Admin startup closed instead of issuing unstable or unkeyed
tokens. Deleting or rotating it regenerates browser equality tokens on the next
successful startup but does
not change authoritative device configuration. For the single configured Cloud
account, a locally named broker ref and discovery's canonical `zendure_cloud` ref
normalize to the same account scope; multiple configured Cloud refs remain
distinct and are never merged by assumption. A discovered serial that is already
configured over another connection renders as an **Alternative connection** row
with a **Use connection** action that switches the configured device's connection
in place — name, enabled state, and common tuning values preserved, stale
transport fields removed — never as a second **Add inverter** result. The
same serial can never enter the draft twice across transports; the backend
merge additionally enforces duplicate-identity and identity-conflict
validation, so a buggy client cannot apply a duplicate. Outside the sole-account
alias normalization above, the same raw route ID under different
broker/account/product scopes produces different tokens and is not merged. If
serial and scoped-token evidence point at different configured devices, preview
fails closed with an identity conflict.

The **Discovery sources** rows under the discovery actions expose the setup
flow's source-config blocks (local MQTT credential pool, Zendure credential) by
**moving the parked DOM nodes** (`#inline-config-parking`,
`data-inline-config`) into maintenance slots
(`data-maintenance-source-slot`) — the same nodes with their bound handlers,
never copies. The setup re-render's `parkInlineConfigs()` skips a node mounted
in Maintenance; closing a row or switching the admin view parks it back. mDNS
has no maintenance row: it refreshes automatically with every run, and
enabling/disabling it stays a setup decision.

The shared handlers select their request contract from the node's current
owner before sending anything: mounted in a Maintenance slot they call the
generic `/api/discovery/...` routes (Admin session + CSRF only), mounted in
Guided Setup they go through the operation-gated `/api/setup/discovery/...`
aliases with the confirmed `X-Setup-Operation-ID`. Maintenance credential
actions therefore never depend on Guided Setup transition state — they keep
working for manually installed systems and after Setup state files were
cleaned up or removed during recovery — while Setup keeps its
confirmed-operation gate for every alias, connectivity probes included (broker
probe and the Zendure credential test persist discovery-store state, so they
are not exempt).

## Current limitations

- The Admin Console requires a password, but is still LAN-only by design. Run it
  only on a trusted local network (see [Security note](#security-note)).
- InfluxDB restore in Admin is limited to **bundled** InfluxDB and is
  orchestrated through the EMS CLI restore flow (Admin never implements a
  separate InfluxDB restore engine). External InfluxDB is not covered (see
  [admin-backup-restore.md](../user/admin-backup-restore.md)).
- No SSDP/ARP discovery and no `ping`/`nmap`/`arp` shell-outs.
- MQTT discovery is read-only. Local brokers use a brief anonymous,
  subscribe-only topic listen; the Zendure cloud broker uses the saved Zendure
  API token over TLS. Neither publishes, issues `properties/read|write`, nor promotes MQTT
  devices into `config.json`.

Config generation/apply, guided upgrade, deployment, and a full preview-first
backup/restore flow are implemented (see the setup and maintenance guides). The
discovery result model is shaped so a device can be promoted (config name,
display name, role, per-device parameters) without a schema change.

New inverter promotions use the compact operational name `INV_n`. One allocator
covers Local API, local MQTT, Zendure cloud MQTT, and manual entries, while the
descriptive display/model name and physical serial or device ID remain separate
metadata. Existing configured names are never rewritten automatically, and a
transport change carries the current operational name to the replacement entry.

## Devices-step scan actions

The Devices step has two single-purpose toggle buttons, each of which starts a
run and — while that run is active — becomes its own **Cancel** control:

- **Run discovery** first finishes the network detection + LAN device scan in
  the browser, then triggers the backend-orchestrated run
  (`POST /api/discovery/run` with `{"refresh": true}`), which refreshes every
  enabled source (mDNS, Local MQTT, Zendure cloud MQTT) exactly once and
  returns the unified result; the UI never re-implements that fan-out. It is
  triggered automatically the first time the Devices step is opened. After a
  completed run it reads **Run discovery again**. A passive `N sources enabled`
  status shows how many sources the button will scan.
- **Scan networks** re-runs only the network detection and LAN device scan
  (clearing the per-session scan memory so already-scanned networks are scanned
  again).

Cancelling stops the in-flight scan but keeps devices already found (it bumps the
scan session generation so queued/running scans abandon their results; it is not
a results reset). The device scan starts as soon as the first network is found
and stays active until the gateway probe has finished adding networks and every
LAN network has been scanned, so a slow gateway probe never cuts the run short.

The backend probes a network with one scan at a time. `POST /api/discovery/scan`
for a network that is still being scanned, from another tab, another session or
a scan started again right after Cancel, answers with that running scan's
`scan_id` instead of probing every host a second time; another address in the
same range counts as the same network, whatever timeout or worker count the
second request asked for. Once the scan has ended, the network can be scanned
again.

The local MQTT brokers and the Zendure cloud are each refreshed by one caller at
a time, whichever route asks: Setup's run (`POST /api/discovery/run` with
`{"refresh": true}`), Maintenance's `POST /api/discovery/mqtt-brokers/refresh`
or `POST /api/discovery/zendure-cloud-mqtt/refresh`. The cloud listener signs in
with the account's one MQTT client id, which a second session would drop, and a
broker refresh's results are discarded once a newer one has started. A refresh
asked for while one runs with the same inputs (for the cloud the saved Zendure
key, for the brokers the known broker endpoints and the pooled discovery
credentials) is answered with that refresh's result. One with other inputs, a
key or a pooled credential saved in between, waits until the running refresh has
ended and then reads its inputs again, so no caller is answered from
credentials replaced before it asked.

The cloud candidates belong to the key they were read with. Saving another key,
or removing it, drops them, and a cloud refresh or the deviceList seed of a
discovery run that ends after its key was removed or replaced keeps nothing of
what it read: its devices do not enter the trusted proposal set that
config-preview resolves selections against, and its status does not land on the
record of a key saved since. The callers of such a refresh still get the answer
read with the key they asked with. A credential test, the validation of a save
included, records its status the same way: only on the record of the key it
tested, and only while that key is the saved one, so testing a key that is not
saved leaves the saved key's status alone. Each of these writes rewrites the
whole record, token included, and holds the lock a key change takes, so a
status written while the key is deleted cannot bring the key back.

The EMS signs in to the Zendure cloud broker with the same client id: applying a
cloud device stores the deviceList `client_id` in the EMS's cloud runtime record,
and the EMS connects with it. A discovery listen under that id would drop the
EMS's session for the whole window, and both would knock each other off on
reconnect. So while an enabled `zendure_cloud_mqtt` broker profile of the
installed config signs in with this account's client id — read as the EMS runtime
builds its brokers, each cloud record resolved —, every cloud refresh reads the
deviceList only and never connects. The same holds while the EMS's live status
(`data/live/zendure-mqtt-status.json` in the live directory, [storage.md](storage.md);
the snapshot the Maintenance telemetry status
reads) shows a connected cloud broker and a cloud runtime record carries this
client id: the default record, or one a broker profile names, enabled or not. That
covers a broker change the config editor applied and lists under "Needs an EMS
restart": disabling or removing the cloud profile leaves the EMS signed in under
the id until it restarts. The result carries `mqtt_status: "ems_session"` and a
`mqtt_message` saying live telemetry was not sampled, which the cloud panel shows;
the discovery run's per-source `refresh` block carries the same two fields, and
Setup's discovery run writes that message, or the cloud refresh's failure, into
the cloud panel as well. A config that exists but cannot be read, or a connected
cloud session no readable cloud record names, is treated the same way, since the
EMS's session cannot be ruled out. A live status that is missing, stale (older
than three minutes) or malformed adds nothing, and the config alone decides: the
running EMS writes it on every loop, so it is missing or stale only while no EMS
loop runs or the EMS could not build its MQTT runtime, and a fresh install, where
no EMS has run yet, still listens. Without an installed config (a fresh install),
with the cloud profile disabled and no connected cloud broker in the live status,
or with a profile of another account, the refresh listens as before. The
candidates are then those of a listen that saw no telemetry: model, serial,
product key and route id come from the deviceList, so a proposal keeps its model
and write route, while the topic family, metrics and capabilities only telemetry
shows stay unknown and the proposal is flagged `waiting_for_mqtt_telemetry` and
`unknown_topic_family`.

## Network suggestions

The page lists detected local networks (`GET /api/discovery/networks`) so you can
start a scan without knowing your CIDR. Each entry shows the interface, address,
a **Recommended** or **Advanced** badge, and a `Scan this network` button.
Manual CIDR entry always remains available.

Detection is Linux stdlib only (`socket.if_nameindex` + `fcntl` ioctls +
`/proc/net/route`) — no shell-out, no packet capture, and it runs only when the
API is requested (opening the Devices step, **Run discovery**, or **Scan
networks**). It never starts a scan on its own.
Networks broader than `/24` are narrowed to a scan-safe `/24` around the
interface address, and public ranges are never suggested.

Likely Docker/container bridge networks (`172.16.0.0/12`, or `docker*`/`br-*`/
`veth*` interfaces) are de-emphasized: they are moved out of the primary list
into a collapsed **Advanced: Docker/container networks** section. They are not
removed — you can still expand and scan them manually.

## Gateway candidate probe

Directly connected networks are detected automatically, but IoT/energy devices
often live in another routed VLAN/subnet behind the home router. Alongside
direct-route detection, the page automatically probes a short list of common
gateway addresses (`POST /api/discovery/gateway-probe`) and adds the matching
`/24` of any responder to the same network list. It re-runs whenever network
detection runs (**Run discovery** / **Scan networks**).

- Router API integration is intentionally out of scope; this is a generic,
  home-network-friendly heuristic.
- It uses cheap TCP connect probes (ports 80/443/53) with a short timeout and
  bounded parallelism — no ICMP/ping, no shell-out, no background loop.
- Candidates are `192.168.{0,1,2,10,20,30,50,100,178}.1`, with `.254`
  fallbacks for the same subnets.
- A responding candidate only means the network is **probably reachable**, not
  that it definitely exists. Reachable candidates are added to the same
  **Available networks** multi-select list (with a **Gateway** badge and a note
  that they were discovered indirectly and are not directly connected to this
  host). Non-responding candidates are simply not added. The probe runs
  automatically with network detection; there is no separate manual trigger.
- It never scans a full `/24` on its own — you still start the normal device
  scan explicitly. It never writes `config.json`.

The **Discovered devices** section has a **Keep previous results** toggle. When
on, devices from successive scans accumulate (useful when scanning several
networks one after another); when off, each scan starts from a fresh result.

In Docker bridge mode, reaching a routed VLAN depends on host routing; host
networking (below) gives the most realistic LAN/VLAN view.

## Live mDNS discovery

The page runs mDNS discovery in the background while it is open and merges
discovered Zendure devices, Shelly meters, HomeWizard P1 Meters and powerfox
poweroptis into the same **Discovered devices** list.

- **Service types:** `_http._tcp`, `_zendure._tcp`, `_shelly._tcp`,
  `_homewizard._tcp` and `_hwenergy._tcp`. General HTTP services are ignored
  unless their instance name starts with `Zendure-`, `shelly` or `powerfox`.
- **HomeWizard:** a `_homewizard._tcp` or `_hwenergy._tcp` service is verified
  by the same TLS handshake on port 443 as the scan, whatever port it
  advertises, so only a P1 Meter whose certificate HomeWizard issued is shown.
- **powerfox:** a poweropti's local API answers nothing without its API key, so
  an `_http._tcp` service named `powerfox…` is offered as an unverified grid
  meter that still needs `grid_meter.token`, the device ID on its label.
- **Verified, not assumed:** an mDNS hit is only a candidate. It is verified the
  same way a network scan is (`GET /properties/report` for Zendure) before it is
  shown as a real, config-ready device. Unverified candidates are not promoted.
- **Own discovery source:** mDNS **always merges** and **never clears** manual
  scan results. It does not depend on the **Keep previous results** toggle (that
  toggle only controls manual-scan replace-vs-keep behavior).
- **Dedup / update:** devices are keyed by serial number where possible; the same
  device found by mDNS and a network scan shows as one entry with both sources.
  IP/port and `last_seen` update when a known device reappears at a new address.
- **Stale marker:** a device is marked *stale* after ~2 minutes without an event
  and stays visible (marked *old* after ~10 minutes) until you clear results.
- **Status:** the **Automatic Zendure discovery** control shows whether discovery
  is running, disabled, or unavailable and reports the verified-device count.

API: `GET /api/discovery/mdns/status`, `GET /api/discovery/devices`,
`POST /api/discovery/mdns/enable`, `POST /api/discovery/mdns/disable`.

mDNS uses the `zeroconf` library, which is installed in the Admin image. It
remains optional for direct host-Python previews; if it is absent, automatic
discovery reports an unavailable dependency and the rest of discovery keeps
working. mDNS is link-local multicast: it typically only works within the same
LAN/VLAN, so **host networking is recommended** (see below). A separate IoT VLAN
needs mDNS reflection on the router, or you fall back to the gateway probe /
manual CIDR scan. No `config.json` is written.

## Local MQTT discovery

MQTT brokers are shown separately from EMS devices. The mDNS listener resolves
`_mqtt._tcp.local.` service name, hostname, address, port, and TXT data. The
normal network scan automatically checks the same selected or manually entered
validated network, using short bounded TCP connects to ports 1883 and 8883.
There is no separate MQTT network selector or probe button. An open port is only
a conservative broker candidate; it is not treated as config-ready.

Each broker candidate can additionally show read-only **hardware candidates**
grouped under it. On refresh, Admin infers the endpoint's transport (`1883` →
plain, `8883` → TLS; an explicit `tls` flag from mDNS/details overrides this) and
runs an attempt matrix against each reachable broker: **anonymous first, then every
saved discovery credential**. Each attempt subscribes briefly (`Zendure/#`,
`iot/+/+/#`, `/+/+/#`, plus one filter per external hardware catalog
entry, such as `ems-solarflow/+/+`) with a bounded timeout and classifies the topics
it sees with the EMS Core classifier the runtime reads telemetry with: into the
Zendure topic families (`zensdk_ha_scalar`, `legacy_zendure_json`,
`legacy_zendure_json_alt`, plus the discovery-only
`legacy_zendure_json_write_observed`) and the catalog's own families
(`ems_solarflow`). A topic of any other shape, a catalog prefix with a key the
catalog does not list, or a catalog topic whose payload the runtime would not
read is no candidate at all, and neither is a catalog device that has not
reported its required key (`inverterPower`), so a broker carrying only such
topics reports "no hardware topics". A Zendure scalar device
(`Zendure/<component>/<device>/<metric>`, or the cloud-prefixed
`<appKey>/<component>/<device>/<metric>`) is found only on a topic whose metric
is a property the EMS reads from a Zendure report — the
`DEVICE_STATE_PROPERTIES` list `parse_device` reads, in `ems/models.py` — or on
the exact D0 grid-meter topic `Zendure/sensor/<serial>/totalPower`; a
`totalPower` under `number`, `select` or `sensors` finds none. Once found, the
device takes every metric name it reports, also those that arrived before the
property did (kept per device, bounded like a candidate's metrics, at most 64).
Discovery keeps names, not values, so a capability the runtime infers from a
value (multi MPPT from `chargeMaxLimit` of 2400 W or more) is not inferred
here. An ESPHome
entity publishes `<prefix>/sensor/<name>/state` (also under `switch`,
`binary_sensor` or `number`, plus `command`, `availability` and MQTT discovery
`config` topics), which has the same shape; each entity is a device of its own
and none carries such a property, so the node is not offered as a Zendure
device even when its prefix is `Zendure`. A node under any other prefix is not
received, except under `iot/` or a leading `/`, where its topics are received
and classified unknown. The EMS runtime classifier is unchanged by this rule. A
catalog device becomes a read-only
`external_mqtt` proposal (see
[External Devices over MQTT](configuration.md#external-devices-over-mqtt-external_mqtt)),
and only from a local broker. A topic
family names the observed telemetry schema (which parser reads the payload),
never the hardware generation: a new ZenSDK device (e.g. a SolarFlow 800 Pro 2
on the Zendure cloud broker) publishes the leading-slash JSON report that is
classified `legacy_zendure_json_alt`, so the user-facing hardware generation is
resolved from the product model where known (neutral schema aliases:
`zendure_json_report` / `zendure_json_report_leading_slash`; the stored
`legacy_*` config values remain valid). Device id,
serial, model hint, metrics, and sample topics are extracted from topic paths and
— only where present and valid — JSON report payloads. Anonymous is always tried;
a failed credential never suppresses the next one; one broker's failure never
stops the others. Each candidate carries redacted `attempts` (stable
`mqtt-probe:<host>:<port>:<transport>:anonymous|credential:<id>` identity, label,
status, device count) so the UI can explain what worked, and device candidates are
de-duplicated across attempts. The discovery pass itself is read-only:

- It never publishes and never writes `acMode`/`inputLimit`/`outputLimit`.
- Passwords are never shown or logged.
- The same serial/device id seen on two brokers stays as two separate
  candidates (the candidate id embeds the broker id); candidates are never
  merged across brokers.
- Collected topics and candidates per broker are bounded; malformed
  topics/payloads are ignored rather than fatal.
- Nothing is promoted into `config.json`. The running EMS still uses exactly one
  configured connection method per device, decided later in the Config step.

Topic discovery requires `paho-mqtt` in the Admin image; when it is unavailable
discovery degrades to broker-endpoint-only candidates.

### D0 grid-meter mapping from local MQTT

A hardware candidate whose only grid-power evidence is `totalPower` is classified
as a **grid-meter candidate** (`role_hint = grid_meter_candidate`, `read_power`
true, `write_output_limit` always false). When such a candidate is observed on a
**local** broker (`source_type = local_mqtt`) under the `zensdk_ha_scalar` family
and carries an exact observed `Zendure/sensor/<serial>/totalPower` topic, its
proposal gets `target = grid_meter` and a read-only `grid_meter_fragment`
(`type: zendure_smartmeter_d0`, `payload_format: number`, referencing the local
broker profile via `broker_ref`). The Admin then offers **"Use as grid meter"**
instead of adding a telemetry device, writes the result to the central
`grid_meter` block (never to `devices[]`), keeps exactly one grid meter active,
and never silently replaces an already-selected grid meter.

Guided Setup and Maintenance offer the same action from the same helpers: the
hardware role (`mqttProposalHardwareRole`) decides that a proposal is a grid
meter, and one shared mapping (`mqttGridMeterConfigFromProposal`) turns the
trusted fragment into the `grid_meter` config model. In Maintenance the action
writes only the in-memory draft — the live config still changes through the
normal preview → validate → backup → apply workflow — and replacing an already
configured grid meter asks for confirmation first.

The meter's `broker_ref` may name a broker that was discovered in this session
and is not declared in the config yet. The adopted draft therefore carries the
same non-secret broker block an MQTT inverter draft entry carries
(`mqttProposalBrokerProfile`: ref, host, port, TLS mode, `credentials_ref`,
source), and the Maintenance merge provisions it through the one shared broker
resolver both consumers use: an endpoint already declared under any ref is
reused, a new endpoint provisions its own profile, and a ref that exists with a
different endpoint is refused (`zendure_mqtt_broker_conflict`) instead of being
replaced. The block is attached only after a replacement is confirmed, so a
declined replacement leaves no unreferenced profile behind, and a Zendure Cloud
endpoint is never provisioned for a grid meter (EMS Core accepts only a
`local_mqtt` broker there).

Weak or unsafe evidence never becomes an auto-applicable D0 grid meter: a bare
`totalPower` metric without an exact safe local topic keeps only a role hint plus
a `grid_power_metric_seen_but_topic_unavailable` warning; the `number/…` write
channel, extra path segments, foreign/custom prefixes, and cloud topics (whose
prefix is the secret account app key) are all rejected. Cloud MQTT D0
auto-mapping is **not supported** in this release. Such a grid meter keeps its
grid-meter card and a disabled **"Use as grid meter"** action — it is never
offered as an inverter. Local HTTP remains the recommended Zendure grid-meter
path (see [configuration](configuration.md)); MQTT is an optional alternative.

Credentials are a reusable **discovery credential pool**, not per-broker
connection config: the Local MQTT inline config exposes only a compact
label/username/password form and the saved-credential list (**Optional discovery
credentials**). There is no broker host/port/TLS form in Discovery — endpoints are
found automatically and adding devices happens later in the Config step. Each
saved credential's username/password is stored encrypted in `config/secrets`
(`mqtt-discovery-<id>.json`) and only its redacted status (`username_configured`,
`password_configured`, `credentials_encrypted`) is ever returned. Pooled
credentials ride only on the transient per-attempt broker copy handed to topic
discovery; stored/returned candidates never carry a username or password.

API: `GET /api/discovery/mqtt-brokers`,
`POST /api/discovery/mqtt-brokers/refresh`, and
`POST /api/discovery/mqtt-brokers/probe` with `{"cidr": "192.168.178.0/24"}`.
Broker candidates carry `transport`, `auth_mode`, and `mqtt_connect_status`, and
the probe response lists `tested_combinations` (per port/transport: hosts checked
and open endpoints). Broker candidates also carry an optional `devices` array of
hardware candidates. Refresh restarts mDNS browsing, rechecks known broker
endpoints, and runs the read-only topic discovery for reachable brokers. Probes
do TCP-level checks only; they do not authenticate or create permanent
connections.

### Connection-profile identity and idempotent apply

A broker **connection profile** is identified by its secret-free
`(source, host, port, tls, tls_insecure, credentials_ref)` tuple
(`normalized_broker_identity`). This single rule governs broker equality across
Admin proposal building, config preview and Core:

- Two selections on the **same** endpoint with the **same** `credentials_ref`
  (for example a D0 grid meter and a control device discovered together on one
  authenticated broker) resolve to **one** shared broker profile — never two.
- Two selections on the same endpoint with **different** `credentials_ref` (two
  accounts on one host) stay **distinct** profiles and, at runtime, distinct
  MQTT services with isolated reads and writes.

Setup apply builds on the release template alone: a config already installed
is replaced, not merged, and only its `dashboard.auth_file` is carried over, so
a repeated apply never meets a device it configured before. A genuine conflict
in the selection still blocks — an HTTP device and an MQTT proposal that share
a serial (two transports for one physical device), or two distinct proposals
for the same device id in a single apply.

The full setup-to-runtime lifecycle (discovery → trusted proposal → preview →
apply → `config.json` → Core credential resolution → runtime → telemetry →
controller → transport-specific publish → cleanup) is guarded by the **MQTT
release contract** test suite (`tests/test_mqtt_release_contract_*.py`, harness
in `tests/helpers/mqtt_release_contract.py`, map in
`tests/helpers/MQTT_RELEASE_CONTRACT.md`). Its fast tier uses fake MQTT/HTTP
transports; the `-m docker` tier proves the same boundaries against a real local
`eclipse-mosquitto:2` (auth, ACL isolation, TLS). Real **Zendure hardware**
control is not part of this validation; per-generation physical-hardware
validation status is tracked in
[supported-setups.md](../user/supported-setups.md).

### Connection candidate states

Setup and Maintenance classify every discovered inverter connection with one
shared contract (`inverterCandidateConnectionState` in `admin/static/admin.js`)
and render exactly one contextual action per candidate. The candidate pool is a
*connection* pool, keyed by identity + connection source + broker scope, so an
alternative connection for an already configured inverter stays offered; it is
built from the current trusted proposal set only, so an obsolete alternative
disappears with the discovery generation that produced it.

The trusted proposal set itself keeps those alternatives apart. One physical
inverter reachable over a local broker *and* over the Zendure account is two
selectable connections, not one observation seen twice, so `proposals_from_sources()`
deduplicates strictly by concrete connection scope — source, broker/account
reference, trusted endpoint, topic family and route (`connection_dedup_key`) —
and never by physical identity. Local broker b1, local broker b2 and the Cloud
account stay three proposals for one serial; only an observation of the very same
connection collapses. Physical grouping happens afterwards and separately: the
shared `physical_identity_token` marks them as alternatives for one logical
inverter, which is what keeps a switch from creating a second configured device.

| State | Condition | Action | Effect |
|---|---|---|---|
| `new` | no configured inverter matches the candidate's physical identity | **Add inverter** | adds a new logical inverter |
| `active` | same physical inverter, same connection source and broker scope | **Active** (disabled) | none |
| `alternative` | same physical inverter, different concrete connection | **Use connection** | switches the existing logical inverter in place |
| `identity_conflict` | contradictory identity evidence (shared route alias, different visible serials) | **Identity conflict** (disabled) | none — fail closed |

This table applies to proposals whose hardware role is **inverter** (and to
unclassified candidates, which keep the explicit inverter action). A proposal
classified as a **grid meter** never enters it: it resolves against the central
`grid_meter` draft instead and offers **Use as grid meter** / **Added to draft**
/ **In config**, or a disabled **Use as grid meter** when the proposal carries no
trusted mapping.

User-facing connection labels come from one helper (`connectionLabelFor`):
`local_api` → **API**, `local_mqtt` → **MQTT**, `zendure_mqtt` → **Zendure
MQTT**, `modbus_tcp` → **Modbus TCP**, anything unrecognized → **Unknown**. Internal enums, config types and
transport identifiers are unchanged.

**Use connection** never opens a confirmation dialog and never creates a second
device. It routes to the existing switch helpers
(`switchInverterTransport` / `mconfigSwitchInverterTransport`) with a trusted
identity reference only — a visible serial or an opaque identity token; route
device ids, product keys and credentials are never placed in DOM attributes.
The switch carries the config name, the enabled state and every common
(transport-independent) `devices[]` value; only connection fields are replaced,
and stale fields of the previous connection are removed. Config Preview remains
the review step: the backend re-resolves the trusted proposal and re-runs
identity, route, broker and capability validation before any config is written.

Same config type is not the same connection. The merge classifies a Zendure MQTT
draft entry against the stored device with
`zendure_mqtt_connection_switched()` (`admin/zendure_mqtt_config_draft.py`),
comparing the resolved transport source, broker ref and topic family — a stored
config that omits `mqtt.source` resolves it from its broker profile, so a
same-transport reselection is not read as a cloud/local change. An ordinary
field edit and a pure route enrichment stay ordinary edits, and a no-op draft
still applies byte-identically.

Only a **server-resolved** proposal selection can switch a stored device's
connection. Every generated proposal carries a non-empty id, so
`_resolve_maintenance_mqtt_draft()` requires one: a draft entry that names a
stored device (`original_name`) and submits a `broker` endpoint block without a
resolvable `proposal_id` is refused with `mqtt_proposal_untrusted`, and both
Preview and Apply answer `400` with `status: "invalid"` before any backup or
config write. A submitted broker block is not evidence that the connection it
names was ever discovered — every byte of it is browser-controlled.

After a selection resolves against current trusted discovery state, the server
marks the entry with the internal `trusted_connection_selection` flag
(`TRUSTED_CONNECTION_SELECTION_FIELD`). The flag is stripped from every
submitted entry first and is never read from browser JSON. The merge treats it
as the sole switch authorization: `_selected_mqtt_connection()` returns nothing
without it, and an unmarked endpoint block on an entry the merge resolved onto a
stored device is refused with the same `mqtt_proposal_untrusted` code — so the
identity index cannot be used to re-home a device by submitting the entry as if
it were new. Adding a **new** manual MQTT device keeps its own explicit path:
that entry binds to no stored device, so its broker block still provisions a
profile through the manual workflow's own validation.

A resolved proposal authorizes the **connection**, not the device. It proves that
the connection exists and that the browser did not invent it; it does not prove
that the connection belongs to the configured inverter the draft names. A
proposal-backed entry that edits a stored device must therefore also share
trusted identity evidence with it (`same_physical_inverter_evidence`): a shared
physical serial, a shared trusted identity token, or a shared scoped route the
proposal enriches with a serial. Otherwise the selection is refused with
`mqtt_proposal_identity_mismatch` — *"The selected connection belongs to a
different inverter"* — and both Preview and Apply answer `400` with
`status: "invalid"` before any broker profile, preview payload, backup or config
write. Both sides of that comparison are read server-side: the stored config
entry named by `original_name`, and the connection the resolver itself wrote onto
the draft entry. Removing or overwriting the browser's `serial_number`,
`device_id` or `physical_identity_token` therefore changes nothing. The merge
layer repeats the check independently and leaves the stored entry untouched, so
a draft that never passed the HTTP boundary fails closed too. `original_name`
stays authoritative for an **ordinary manual edit**, which may still correct a
configured serial or route under the existing validation — the distinction is
the trusted-selection marker, not the name.

Because the selected endpoint arrives under a freshly generated `broker_ref`,
that ref is first canonicalized against the already declared profiles for the
comparison. Without it one physical broker declared as `local_b1` and offered as
`local_mqtt_<slug>_<hash>` would compare as two scopes, and a route-only device
could never be enriched by a proposal for its own route.

On a switch, `materialize_maintenance_device()` drops the connection-owned keys
of the old connection (`mqtt`, `capabilities`, route/product ids,
`hardware_profile`, `power_write_profile`) before the draft projects the
selected one, so broker, transport source, topic family, base topic, route and
write profile land as one whole rather than as individually patched fields. The
same shared broker resolver used for newly added devices, transport switches
and the MQTT grid meter then runs (`_resolve_draft_broker_ref`): a matching
endpoint reuses its existing profile under any ref, a new endpoint provisions
one, and a ref that already names a different endpoint is rejected as
`zendure_mqtt_broker_conflict` instead of being replaced. The connection a
proposal selects is proposal-owned: `_resolve_maintenance_mqtt_draft()`
overwrites the browser's `mqtt.broker_ref`, `source`, `topic_family`,
`base_topic` and `write_protocol` from the trusted fragment, so a crafted draft
cannot re-home a configured inverter onto a foreign broker.

### Physical inverter identity and route aliases

One physical inverter can be observed under more than one trusted identity: a
physical **serial**, a scoped **MQTT route** (`source` + Cloud-account/broker
scope + product/topic scope + device id), and a local **API endpoint**. The
identity resolver (`ems/device_identity.py`,
`resolve_inverter_identity_evidence`) returns all of them as an *evidence set* —
a strongest **primary** plus trusted **aliases** — rather than a single
destructive priority result. This is what lets a device keep its scoped-route
alias even after a physical serial is later learned.

- **Alias matching.** Two observations are the same logical inverter when *any*
  trusted alias intersects. A configured **route-only** Cloud device therefore
  still matches a later proposal for the **same route that now carries a serial**
  (and vice versa): the shared route alias resolves them to one device, so
  Maintenance shows it *In config*, offers no second *Add*, and enriches the
  existing entry rather than creating a duplicate. Enrichment preserves the name,
  enabled state, common tuning, transport and broker reference and adds only the
  new trusted serial, still through normal preview/apply confirmation.
- **Conflict fails closed.** When a shared scoped route is combined with two
  **different** physical serials, the aliases contradict each other (the route
  says one inverter, the serials say two). The merge refuses to guess
  (`device_identity_conflict`) and the browser renders a blocked *Identity
  conflict* state — never an automatic merge, never *Add as independent
  inverter*. Sharing a serial is never a conflict: the same serial may gain
  additional routes or Cloud-account scopes.
- **One identity, several connections.** Because a shared serial is not a
  conflict, distinct Local MQTT and Zendure MQTT connections legitimately carry
  one physical identity. Grouping them under that identity is what makes them
  *alternatives* for a single logical inverter; it must never collapse them into
  one connection, or the direction of a switch that starts from the observed
  connection becomes unofferable.
- **Browser tokens are opaque and equality-only.** The browser matches on
  keyed, non-reversible HMAC tokens — `physical_identity_token` (primary) and
  `physical_identity_alias_tokens` (every alias) — plus a physical serial where
  it is already allowed to be shown. Raw MQTT route ids are never sent to the
  browser as identity material, and the tokens are derived, not authoritative
  config state.
- **Fresh Setup and Maintenance agree.** Both group by trusted alias
  intersection (never by one preferred identity, a display name or a masked
  route), so the same evidence yields the same result in either flow. In Fresh
  Setup a route-only inverter selected before its serial is known keeps its
  **custom name** and its **dismissal** once the serial (and its token) appears,
  renders **one** selected card, and produces **one** device in the preview. A
  route claiming two different serials is blocked the same way it is in
  Maintenance. The full alias set travels with a selection through serialization,
  local storage, reload and the preview payload, but the backend stays
  authoritative — browser alias tokens are grouping hints only.

## Cloud route redaction at external boundaries

Zendure **Cloud** MQTT routes are account-scoped and are masked at every
browser and support-export boundary through
`ems/external_status.sanitize_external_mqtt_status`. Masking is **source-aware**
and decided per node: a node is Cloud-scoped when its `source` is
`zendure_cloud_mqtt`, its `broker_ref` resolves to a Cloud broker, or its value
is a known Cloud route captured elsewhere in the document.

- **Cloud topics are masked** to `iot/…/…/<suffix>` or `/…/…/<suffix>` for any
  recognized suffix — `properties`/`report` as well as `function`/`invoke` and
  custom `custom/vendor/action` routes, whether canonical (`iot/…`) or
  leading-slash. Cloud product/device values are also collected from topic fields
  so the same route stays masked in free-form log/error text and mapping keys.
- **Local MQTT topics are preserved.** They carry user-controlled local
  identifiers, not Cloud account routing secrets, so they remain visible as
  useful diagnostics. A mixed local+Cloud status document redacts only the Cloud
  route material, per node — local device labels and topics stay available.

## Zendure MQTT discovery (cloud)

A separate panel below Local MQTT discovery discovers real hardware through the
encrypted Zendure cloud MQTT broker. The discovery pass itself is read-only:
it writes no config, touches no EMS runtime, and never publishes. Discovered
cloud devices join the same trusted proposal set as local candidates, so
selecting one in Setup or Maintenance generates a normal config proposal;
the apply then provisions the cloud runtime credential record automatically
(see the configuration guide).

Credential: the panel takes exactly one value — either a raw **Zendure API
key** or Zendure's base64 **deviceList token** — with no credential-type
selector. The backend auto-detects the shape. A raw key uses the fixed EU cloud
base (`https://app.zendure.tech/eu`); a deviceList token is decoded locally into its
Zendure API base plus `appKey`. Token-provided URLs are restricted to Zendure's
known HTTPS API bases, so a crafted credential cannot turn discovery into an
arbitrary server-side request. The operator never enters a separate `api_url`
or manual broker host/user/password. Requests may optionally carry
`credential_mode`; omitted/empty, `zendure_api_key`, and
`ha_device_list_token` are accepted. Other modes receive a clear
`unsupported_credential_mode` 400. Manual MQTT broker credentials remain a
separate feature in the Local MQTT broker section.

Credential storage (`admin/credential_store.py`): the Zendure API key or
deviceList token is encrypted at rest (`cryptography`/Fernet) under
`config/secrets/zendure-cloud.json`, with the Fernet key in
`config/secrets/.secret-key`, both written `0600` best-effort.
`config/discovery-connections.json` holds only the `token_ref`, never a raw key.
The `admin.secret_store.ZendureTokenStore` shim may still exist internally for
compatibility, but the credential store is the current storage layer. The raw
credential is never returned to the browser and never logged; only redacted
metadata (last check time, status, device count, broker host/port, TLS mode) is exposed.
`GET settings` reports key status without the key. A token an older Admin kept
in its own data directory is imported on the first read and stays there until
the token is deleted, which removes both copies. The import, a save, a delete and
a metadata write hold one lock in the credential store, so a read that imports
cannot bring back a token that a delete or a save is replacing at that moment.

Cloud flow (`admin/zendure_cloud_auth.py`, `admin/zendure_cloud_mqtt.py`):

- Resolve a raw API key to the fixed EU API base, or decode the Zendure deviceList token
  into its allow-listed Zendure `api_url` and `app_key`.
- Sign and POST the Zendure deviceList request to fetch the real device list plus
  the MQTT connection info; that returned host, port, username, password, and
  clientId are the source of truth for the broker. The fixed endpoint path,
  client id, and signing key are Zendure's own server-side contract (it rejects
  other client ids with `code 1002`). The request headers must use a
  **seconds**-epoch `timestamp` and a **5-digit** integer `nonce` — Zendure
  rejects a milliseconds timestamp (`code 1004`) or any other nonce length/format
  (`code 1007`).
- Seed one candidate per device (`discovery_status = device_list_only`,
  medium confidence) using `productModel`/`snNumber`/`deviceName`.
- Connect to the returned broker with **TLS** (paho `tls_set()` before connect),
  MQTT 3.1, bounded per-device subscriptions (`/<pk>/<dev>/#`,
  `iot/<pk>/<dev>/#`, `<appKey>/#`), and enrich matching candidates with
  observed topics/metrics (`discovery_status = mqtt_observed`). Skipped while
  the EMS signs in with the returned client id (`mqtt_status: "ems_session"`,
  see above).

TLS rules: cloud MQTT is encrypted-only and never falls back to plaintext. The
deviceList usually returns the broker without a port; because 1883 is the
*plaintext* port, the effective TLS connection resolves to **8883** when the API
omits a port **or** reports the plaintext `1883` (a TLS handshake against 1883
always fails, so it is upgraded rather than attempted). An explicit non-plaintext
port supplied by the API is honoured as-is. The Zendure cloud broker presents a **self-signed**
certificate on 8883, so cloud discovery defaults to `encrypted_no_verify`
(encrypted but certificate not verified — never labelled "secure" in the UI).
`system_ca` (verifies chain + hostname) and `pinned_ca` (with a configured CA
file) remain available. A TLS/connect failure is surfaced as an actionable
sub-status and never crashes Admin: the deviceList candidates are still returned,
and because the device list itself succeeded the persisted `last_status` stays
`ok` (only a deviceList failure is a hard error).

Redaction: appKey, productKey, and deviceKey are never sent to the browser raw —
candidate ids prefer the serial, keys are masked, and observed topics have the
account-scoped segments redacted. Serial numbers may be shown in the local Admin
browser but are never written to server error text.

API (all require Admin auth):

- `GET /api/discovery/zendure-cloud-mqtt/settings` — redacted credential status.
- `POST /api/discovery/zendure-cloud-mqtt/token` — save/replace the API key or
  deviceList token; another key drops the cached cloud candidates.
  Field `api_key`; explicit modes `zendure_api_key` and `ha_device_list_token` are accepted.
- `DELETE /api/discovery/zendure-cloud-mqtt/token` — forget the credential +
  cache.
- `POST /api/discovery/zendure-cloud-mqtt/test` — deviceList only (no MQTT
  connection); returns the device count and broker. Uses the supplied `api_key`
  / token or the saved one; the status is recorded only for the saved key.
- `POST /api/discovery/zendure-cloud-mqtt/refresh` — full cloud discovery
  (deviceList + read-only TLS MQTT listen, deviceList only while the EMS holds
  the account's MQTT session), returns cloud candidates.

The deviceList request uses a generous ~25s timeout (clamped at ~30s) because the
live Zendure endpoint can take ~14-15s to respond; a slow response surfaces a
distinct, redaction-safe timeout message rather than a generic failure.

Cloud discovery needs neither the EMS nor InfluxDB and works during a fresh
install when only the Admin container exists.

### Cloud candidates as config proposals

Cloud candidates are part of the one **trusted proposal set**
(`proposals_from_sources()` in `admin/zendure_mqtt_config_proposals.py`):
`GET /api/discovery/mqtt-proposals` returns local-broker and cloud proposals
together, and the config-preview trust resolve validates submitted selections
against exactly the same combined set. Cloud proposals carry
`broker_ref: "zendure_cloud"`; selecting one provisions the well-known
`zendure_cloud` broker profile in the preview (TLS, secret-free
`credentials_ref`) and requires the saved Zendure account credential
(fail-closed otherwise). Rules:

- A device already proposed on a discovered **local** broker is not offered a
  second time via the cloud (the local connection wins); a cloud-only device
  keeps its cloud proposal.
- deviceList-only candidates (no observed MQTT telemetry yet) become proposals
  flagged `waiting_for_mqtt_telemetry`; masked-only identifiers (`…`/`••••`)
  never become proposals.
- The Admin-only cloud TLS modes (`encrypted_no_verify`, `pinned_ca`) are
  translated to the canonical `insecure_no_verify` before proposal endpoints
  are recorded, so no Admin-only mode string reaches config preview.
- Local proposal ids keep their `:g<generation>` stamp from the broker store;
  cloud proposals take no part in that generation/TTL bookkeeping.
- A **Cloud** proposal's selection id is anchored to its scoped-route opaque
  token (`zendure-mqtt:<route-token>:<broker_ref>`), so it stays **stable while
  the physical serial is enriched** — a stored route-only Cloud selection still
  resolves after the same route gains a serial, without re-adding the inverter.
  Local proposals keep their serial-based id (local generation freshness stays
  part of the id); a stale local route-only selection is instead recovered by an
  alias-token remap in trust resolution. Either way, a submitted selection whose
  id predates enrichment resolves to the current proposal only when a trusted
  alias token intersects within the same `broker_ref`; a tampered token, an
  ambiguous match or an unrelated stale id still fails closed. A selection stored
  before route ids were compared case-sensitively may carry a case-folded token;
  it is remapped server-side only, and only when it resolves to exactly one
  current proposal in the same scope — two case-distinct routes that fold to one
  token fail closed rather than merge.

### Mapped devices as config proposals

A device a saved MQTT mapping publishes needs no search: the Admin wrote the
mapping and knows its broker, its account and its
`ems-solarflow/<id>/state` topic. `admin/mqtt_mapping_adoption.py` turns each
active mapped device into the observation discovery would make of it and runs
it through the same `build_proposals()`, so the trusted set holds one proposal
per mapped device, marked `mapping_broker_ref` with the mapping's broker, and
the config preview and apply resolve a selection of it exactly like any other.
Rules:

- The endpoint comes from what the Admin already holds, never from the browser:
  the built-in broker while it is switched on (this host's address, its port,
  the EMS account `ems-mqtt`), a broker `mappings.json` remembers (its
  discovery-pool account) or a local MQTT profile of the EMS (its own account,
  so the profile is reused).
- A broker that is off, unknown or without its account offers nothing, nor
  does a mapping that is switched off: a device added there would only ever be
  stale.
- The id carries no generation, and a discovery proposal of the very same
  connection gives way to it, so a selection made from the mapping panel
  survives a search that runs meanwhile.
- Removing the mapping removes its proposal: a draft that still selects it is
  refused at preview and apply.

The mapping panel adds the device with that proposal when the mapping is
saved; [MQTT mapping](../user/admin/mqtt-mapping.md) describes it from the
operator's side. The mapping view (`GET /api/discovery/mqtt-mapping`) names
each mapped device's connection id under `ems_connections`, so the panel tells
an EMS device read on that connection from the same id read from another broker
and offers to move it. Under `ems_devices` it says, for each external MQTT
device by the id it is published as, whether the running EMS reads it as saved
(`admin/ems_device_states.py`): `known` is false while no fresh control
snapshot names the devices the running EMS read, `reason` then saying why
(`stopped`: no readable `config.json`, or no fresh snapshot this Admin can
read; `unnamed`: a fresh one that names no devices this Admin can compare, from
an EMS of another release), `started_at` says when the EMS that wrote the
snapshot started (so a console can tell a restarted EMS from the one that ran
before), and each device is `running` (read as saved, switched on), `off`
(read as saved, switched off), `waiting` (with `change` `added`, `renamed` or
`changed`, a switch on or off included, as EMS keeps no runtime-state entry for
an external device) or `leaving` (`removed`), with the saved `name` and the
name the running EMS reads it under (`ran`). Of entries sharing an id, the
first switched on names it, and the id is in effect only when EMS read each of
them as saved. Find devices also listens on the built-in broker again
after the Admin restarts, while the broker is switched on, not only after it was
switched on in the same process.

### Docker networking

Network mode and UI bind address are independent concerns. The **network mode**
(host vs bridge) changes what discovery can see; the **UI bind host**
(`127.0.0.1` vs `0.0.0.0`) changes what address the Admin server listens on. Do
not conflate the two.

The installed Admin Console (`install-admin-console.sh`) and the published-image
runtime Compose files default to **host networking**.

- **Host network (default):** improves LAN/mDNS/broadcast/subnet discovery by
  exposing the host's real interfaces, so detection finds your actual LAN. The
  web UI bind is controlled by the Admin server bind host; the image binds
  `0.0.0.0:8090`, so with host networking the UI is reachable on every host
  address. Use it only on a trusted local machine or trusted LAN.
- **Bridge network (`--bridge`):** the container usually only sees Docker
  networks (`172.17.0.0/16`, `172.18.0.0/16`, …), which are not useful for LAN
  discovery, so the UI shows a clear warning and you enter your LAN CIDR
  manually. Docker port publishing controls UI reachability (`127.0.0.1:8090` by
  default).

The source/developer launcher builds from a checkout and defaults to bridge; add
host networking with a Compose override instead of `--bridge`:

  ```bash
  deploy/admin/start-admin-setup.sh --hostnet
  # or manually, on top of any base compose file:
  docker compose \
    -f deploy/admin/docker-compose.yml \
    -f deploy/admin/docker-compose.hostnet.yml up --build
  ```

  Use host networking only on a trusted local machine — the admin UI is then
  reachable on the host's real addresses.

## Preview command

```bash
python3 scripts/serve_admin_preview.py --host 127.0.0.1 --port 8090
```

Then open http://127.0.0.1:8090/#/setup, enter a local CIDR, and start a scan.

## Docker setup (default: deployment-capable)

The normal setup path is deployment-capable out of the box. The launcher
discovers the host Docker socket group id for you and starts the Admin container
in deployment-controller mode (Docker-out-of-Docker), so Step 04 can download
the EMS/InfluxDB images and Step 05 can start the prepared stack:

```bash
deploy/admin/start-admin-setup.sh
```

Then open http://127.0.0.1:8090. Add `--hostnet` to also scan the real LAN
(host networking). The Admin container controls the *host* Docker engine over
the mounted `/var/run/docker.sock`: EMS and InfluxDB run as sibling containers
on the same engine. It ships only the Docker **client** (CLI + Compose plugin);
there is no daemon inside the Admin container and no Docker-in-Docker.

The image is a `python:3.14-slim` base with `requests`, `zeroconf`, and the
Docker client — no Node, no build toolchain, a non-root user, and a read-only
root filesystem. It keeps `/app` read-only. The launcher resolves the real EMS
install root and its `./data/admin` directory to absolute paths and exports them
as `EMS_INSTALL_DIR` and `EMS_ADMIN_DATA_DIR`; the compose files mount each at
that same path inside the container (same-path mounting). This is required when
bind mounts are sent through the host Docker socket, since those sources must be
valid host paths. The launcher also exports the invoking host user's `PUID` and
`PGID`. Admin passes those values to the generated EMS deployment so its
container and mounted workspace use the same non-root identity.

> **Security:** mounting `/var/run/docker.sock` grants effectively
> root-equivalent control of the host through the Docker API. Run Admin Setup
> only on a trusted local machine and never expose the Admin Console to the internet.

Verify the status APIs:

```bash
curl -fsS http://127.0.0.1:8090/api/admin/status
curl -fsS http://127.0.0.1:8090/api/discovery/networks
curl -fsS http://127.0.0.1:8090/api/discovery/mdns/status
curl -fsS http://127.0.0.1:8090/api/setup/deployment/status
```

Step 04 prepares the standard install root as the live deployment target
(`${EMS_INSTALL_DIR}/config`, `.../data`, `.../docker-compose.yml`). It runs the
release bootstrap with `--no-start`, writes `PUID`/`PGID` to the install-root
`.env`, pulls the planned images, and verifies that `config/` and `data/` are
writable by that identity. Admin can now write these standard EMS layout files
directly; it is no longer a read-only config generator.

Because this writes real installation files, Step 04 refuses to replace an
existing standard install without explicit confirmation. If
`${EMS_INSTALL_DIR}/config/config.json` or `.../docker-compose.yml` already
exists and is not an install already owned by a matching Admin deployment marker,
prepare stops with HTTP 409 `existing_install_conflict` (structured with the
resolved `paths`, which files `exist`, and `requires_confirmation`). The wizard
then shows a clear warning and the user must confirm replacement; a fresh install
(neither file present) and an existing Admin-prepared install continue without
extra prompts. Auto-prepare never confirms on the user's behalf.

Once confirmed (or on a fresh/Admin-owned install), it copies an existing
`config/config.json` or `docker-compose.yml` to
`${EMS_INSTALL_DIR}/data/admin/backups/` before writing atomically, reports the
backup paths on the prepare job, and never deletes `data/` or its runtime
databases — so the standard layout is never silently replaced. Before the config
it leaves the request that the next EMS start rebuild `data/runtime-state.json`
from that config (see [runtime state](runtime-state.md#fresh-setup-reset)); when
`data/` refuses it until the permission repair, it is left right after the
repair. Admin-owned state
(the prepared marker) stays under `data/admin/state/`; `data/admin/` holds only
Admin state, backups, staging, and logs. Step 05 is the only wizard step that runs
`docker compose up -d`; it checks the prepared marker, config hash, and mount
writability first, recreates an EMS that already runs (`up -d --force-recreate
ems`, since Compose leaves a running service alone when only its mounted config
changed), then reports Compose service state and dashboard reachability,
probing the dashboard up to sixty times, one second apart: about a minute while
it refuses connections. The EMS's first start moves the generated config's
operating values to `runtime-state.json` and rewrites `config/config.json`.
The marker and the start check, while the generated config still hashes to the
marker's value, and the freshness check of a repeated Step 04 count the live
config as the generated one when it is those generated bytes with some of
their operating values removed and nothing else changed
(`ems.config.only_operating_values_removed`), so that move alone does not leave
the setup unable to confirm, resume or repeat its start. If `config/` or `data/` later have incorrect ownership, the wizard
can repair only those directories and retry the preflight. It leaves
`data/influxdb` alone: the bundled InfluxDB runs as its own user and owns that
directory, and taking it away from a running InfluxDB makes it refuse every
write until it restarts. It does not remove runtime data or Docker volumes.

The repair is normally automatic. As a Linux-only manual fallback from the
install root:

```bash
sudo chown -R "$(id -u):$(id -g)" config data
docker restart ems-influxdb   # only with bundled Analytics: it takes its data back on start
```

### Install-context detection inside the container

The config-preview wizard reuses the EMS path resolver (`ems.paths`) through
`admin/install_context.py` to detect an existing EMS installation: its
`config.json` is the one a setup replaces, and the one the password file
location is carried over from. The minimal `ems/__init__.py` and
`ems/paths.py` are copied into the Admin image so this import chain works; the
Admin image deliberately does **not** carry the full EMS core.

Inside the container `ems.paths.BASE_DIR` resolves from `/app/ems` to `/app`,
which holds only Admin/orchestration code — never the user's EMS install. To
point Admin at the real installation, the launcher exports `EMS_INSTALL_DIR` as
the absolute path of the EMS project root and the compose files mount it at that
same path; `detect_install_context()` then resolves
`${EMS_INSTALL_DIR}/config/config.json` (legacy `${EMS_INSTALL_DIR}/config.json`
still works), `.../data/`, and `.../docker-compose.yml` from there. Because the
install root is mounted at the same absolute path inside the container, that path
is also host-valid — which matters when Admin forwards bind mounts to the host
Docker daemon for sibling EMS containers. When `EMS_INSTALL_DIR` is unset (e.g.
direct Compose use without the launcher), detection does not see the
installation, so a preview knows neither the config it replaces nor where that
config keeps the password file.

The install root mount points at the standard `./config`, `./data`,
`./docker-compose.yml` layout, which is also the live deployment target. Admin
never treats a private `data/admin/deployment/` directory as the runtime EMS
layout; `data/admin/` holds only Admin-owned state, staging, release cache,
backups, and logs.

### Published-image runtime (no source checkout)

`deploy/admin/start-admin-setup.sh` and `docker-compose.yml` build the image
locally from the checkout — the Developer Setup / build-from-source path. Normal
users instead run `install-admin-console.sh`, which needs no checkout: it writes a
self-contained `docker-compose.admin.yml` (published
`ghcr.io/basecubedev/ems-solarflow-admin` image, resolved host paths baked in),
creates `config/` and `data/admin/`, and starts the Admin Console.

The same runtime is also available as fixed repository Compose files that use the
published image with no `build:` section:

- `deploy/admin/docker-compose.runtime.yml` — deployment-capable, **host
  networking** (Docker socket, no port mapping). The end-user default.
- `deploy/admin/docker-compose.runtime.bridge.yml` — deployment-capable, bridge
  networking. Publishes the UI on `${EMS_ADMIN_BIND:-127.0.0.1}:${EMS_ADMIN_PORT:-8090}`.
- `deploy/admin/docker-compose.runtime.discovery-only.yml` — restricted, no
  socket, host networking.

All keep same-path mounting for `EMS_INSTALL_DIR` and `EMS_ADMIN_DATA_DIR`. Host
networking is the default so discovery sees the real LAN; the bridge file is the
opt-in for Docker bridge networking with a published port, matching
`install-admin-console.sh --bridge`. Set `EMS_ADMIN_TAG` to pin an image tag
(default `stable`, the newest release; `latest` is the rolling build of `main`).

### Restricted discovery-only mode

To run discovery and build a config draft **without** granting any Docker
access, start the restricted mode. No Docker socket is mounted, so Step 04
reports that the Admin container was started in restricted mode and the wizard
stays read-only through config generation:

```bash
deploy/admin/start-admin-setup.sh --discovery-only
# or directly:
docker compose -f deploy/admin/docker-compose.discovery-only.yml up --build
```

### Troubleshooting: DOCKER_GID

`start-admin-setup.sh` reads the socket's owning group with
`stat -c '%g' /var/run/docker.sock` (falling back to `getent group docker`) and
exports `DOCKER_GID` for Compose, so you normally do not set it yourself. If the
container user cannot access the socket, Step 04 shows a permission problem;
start Compose directly with an explicit id as a fallback:

```bash
DOCKER_GID="$(getent group docker | cut -d: -f3)" \
  docker compose -f deploy/admin/docker-compose.yml up --build
```

## Raspberry Pi resource note

The container is designed for small Raspberry Pi deployments:

- Pi 4 (2 GB): supported. Pi 4 (4 GB): comfortable. Pi 3 (1 GB): untested — the board is 64-bit and the containers exist for it, and nobody has measured Docker, Admin, EMS and InfluxDB together in that much memory. See [hardware-requirements.md](../user/hardware-requirements.md).
- No permanent discovery daemon — a scan runs only on manual request and frees
  resources when it finishes.
- Idle footprint targets well under 100 MB RSS; a scan raises usage only while
  it runs, with bounded concurrency and short request timeouts.

Scanning the host's real LAN from a Pi works out of the box with the installer's
host-networking default. On the source/developer path, add the
`docker-compose.hostnet.yml` override (see [Docker networking](#docker-networking)).

## Security note

Device discovery scans the local network, so guardrails are enforced:

- CIDR is validated with `ipaddress`; only private, link-local, or loopback
  ranges are allowed. Public ranges are rejected (no unsafe override exists).
- Ranges broader than `/24` are rejected.
- Timeout and worker count are clamped to safe bounds.
- No user input is ever passed to a shell.
- The server sends the same security headers as the dashboard and blocks static
  path traversal; dynamic values are escaped before insertion into the DOM.
- Every non-auth API requires a valid Admin session; mutating requests also
  require the session CSRF token. The Admin session uses its own
  `ems_admin_session` cookie and the shared `config/dashboard-auth.json`
  password (see [admin-architecture.md](admin-architecture.md#authentication)).

The preview binds to `127.0.0.1` by default. If you publish it on `0.0.0.0` or
use host networking, treat it as **trusted local network only** — never expose
it to the internet.

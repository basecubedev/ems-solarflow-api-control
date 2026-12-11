# How EMS SolarFlow fits together

> **Video:** [How the System Fits Together](https://www.youtube.com/watch?v=geY8nICXrEg)

EMS SolarFlow is three pieces of software behind two web pages. This page
shows which one does what, how they are set up one after the other, and where
your power is actually controlled.

## The short version

- **The EMS controls.** It reads your grid meter and your Zendure devices every
  few seconds and sets how much power each inverter delivers. Its dashboard
  shows what it is doing and why. It is the only part that ever sets an
  inverter's output.
- **The Admin Console sets the EMS up and keeps it maintained.** Device
  discovery, the configuration, updates, backups. It does not run the control
  loop. It is also the address you open: one app at `http://<host>:8090` with
  the dashboard's pages under **Dashboard**, once EMS has settings (see
  [The assistant](admin/assistant.md#when-the-assistant-opens)), and its own
  under **Admin**. A browser that kept settings of the console at this address
  before is told so in a note at the top of the page until it chooses
  **Got it**; a browser new to the console is not, nor is anyone while
  nothing is installed yet.
- **The Appliance Manager looks after the Raspberry Pi**, and only exists on the
  [appliance image](appliance/index.md). Operating-system updates, network,
  SSH and backup access, and installing the Admin Console. It never touches
  EMS configuration or devices.

All three ask for the same password. Signing in to the app signs you in to
the EMS's dashboard pages too; reading them needs no sign-in at all.

## The big picture

```mermaid
flowchart LR
    subgraph host["The machine EMS runs on"]
        direction TB
        manager["Appliance Manager · port 8088<br/>Raspberry Pi appliance only<br/>OS updates, network, SSH"]
        subgraph docker["Docker"]
            direction TB
            admin["Admin Console · port 8090<br/>the app: dashboard and admin pages"]
            config[/"config/config.json"/]
            ems["EMS + Dashboard · port 8080, host only<br/>the control loop"]
            influx[("InfluxDB · optional<br/>long-range history")]
        end
    end

    subgraph home["Your installation"]
        direction TB
        meter["Grid meter<br/>Shelly, EcoTracker, Tasmota …"]
        zendure["Zendure devices<br/>battery + inverter"]
    end

    manager -- "installs, updates, repairs" --> admin
    admin -- "writes" --> config
    admin -- "passes the dashboard's pages through" --> ems
    config -- "read at start" --> ems
    admin -. "deploys and upgrades" .-> ems
    ems --- influx
    meter -- "house load" --> ems
    ems <== "telemetry in, outputLimit out" ==> zendure
```

The thick arrow is the only connection that changes what your hardware does,
and it belongs to the EMS.

You open one address, the Admin Console's at port 8090, and sign in once. Its
dashboard pages read the EMS through the console, over a socket file the two
share rather than the network: the console passes each request on, says
whether you are signed in, and the EMS answers it. The EMS's own port 8080 is
published on the host only: while the console is down, for example during its
own update, `http://127.0.0.1:8080` on the host is the dashboard, with its own
sign-in. The Appliance Manager keeps its own page
at port 8088.

On a machine you already run, there is no Appliance Manager: the
[Admin Console](admin-console.md) is installed with one script and takes it from
there. The rest of the picture is the same.

## Where the control happens

The EMS repeats one cycle, by default every five seconds:

```mermaid
flowchart LR
    read["1 · Read<br/>grid meter and<br/>every device"]
    target["2 · Target<br/>how much the house<br/>needs"]
    share["3 · Share<br/>across inverters,<br/>solar first"]
    limits["4 · Limits<br/>ramps, device limits,<br/>deadband"]
    gates{"5 · Safety gates<br/>writes allowed?"}
    write["6 · Write<br/>outputLimit<br/>per device"]

    read --> target --> share --> limits --> gates
    gates -- "yes" --> write
    gates -- "no" --> skip["nothing written,<br/>reason shown"]
    write -. "next cycle" .-> read
```

- **Read.** The grid meter says what the house is taking from the grid; each
  Zendure device reports its battery, solar input and current output.
- **Target.** From that, the EMS works out how much the inverters should deliver
  so the meter sits near zero without running backwards. Each reading counts
  once; a meter whose readings jump can have them smoothed first.
- **Share.** The target is split across the inverters, preferring those with
  solar power available.
- **Limits.** The total moves by at most a few hundred watts per cycle, so one
  stray reading or a kettle of a few seconds moves the output only so far; each
  device's minimum and maximum apply, and tiny changes are not written at all.
- **Safety gates.** A write happens only when writes are allowed for that
  device's connection — the local API, a local MQTT broker or Zendure cloud
  MQTT. [Safety](safety.md) explains the gates.
- **Write.** The new output limit goes to the device.

The dashboard's **Control** page shows this pipeline for the current cycle, so
you can see why the EMS chose exactly this value — see
[Control pipeline](dashboard/control.md). The technical detail is in
[control logic](../technical/control-logic.md) and
[control flow](../technical/control-flow.md).

## What each part does

| | EMS + Dashboard | Admin Console | Appliance Manager |
| --- | --- | --- | --- |
| Runs as | Docker container `ems-solarflow-api-control` | Docker container `ems-solarflow-admin` | Two system services on the Raspberry Pi, outside Docker |
| Address | `http://127.0.0.1:8080`, on the host only | `http://<host>:8090`, the address you open | `http://ems-solarflow.local:8088` |
| Does | Controls the inverters; answers the live flow, devices, energy, history and diagnostics the dashboard pages show | Serves the app with the dashboard's pages; guided setup, device discovery, writes `config/config.json`, deploys and upgrades the EMS, maintenance, backup and restore | OS updates, its own updates, network and WLAN, SSH and backup access, installs, updates, repairs and rolls back the Admin Console |
| Does not | — | Run the control loop or set an inverter's output | Edit EMS configuration, discover devices, or change the EMS container |
| Needed for control | **Yes** | No | No |

## How a system comes together

On the appliance, each part installs the next, and each one is started by you:

```mermaid
sequenceDiagram
    actor you as You
    participant pi as Appliance Manager
    participant admin as Admin Console
    participant ems as EMS

    you->>pi: flash the card, power on, set the password
    you->>pi: Install EMS Admin
    pi->>admin: download, pin, start, check it answers
    you->>admin: Guided setup
    admin->>admin: 01 System Build · 02 Devices · 03 Settings
    admin->>admin: 04 Prepare — writes config.json
    admin->>ems: 05 Start EMS
    ems->>ems: control loop runs, every 5 s
```

1. **The Appliance Manager** comes with the card. You open it, choose the
   password, and its [assistant](appliance/assistant.md) leads you to **Install
   EMS Admin**. See [first start](appliance/first-start.md).
2. **The Admin Console** walks you through the
   [guided setup](admin/guided-setup.md): pick a system build, let it find your
   Zendure devices and grid meter, review the configuration. Nothing is written
   until step 04, and the EMS is not started until step 05.
3. **The EMS** starts and controls from then on. The Admin Console and the EMS
   always come from the same *system build*, which is why they are upgraded
   together with [Guided Upgrade](admin/guided-upgrade.md).

On a machine you already run, step 1 is one command instead: the
[Admin Console install script](admin-console.md). Steps 2 and 3 are identical.
[Docker Bootstrap](docker-bootstrap.md), which started the EMS from the shell
without the Admin Console, is discontinued since v0.11.0; an installation made
with it keeps its dashboard at port 8080 and can move to the Admin Console
where it stands.

## What keeps running when something stops

| What stops | What happens to control |
| --- | --- |
| The Admin Console | Nothing. The EMS keeps controlling, and its own dashboard answers on the host at port 8080. |
| The Appliance Manager, for example during its own update | Nothing. The EMS keeps controlling. |
| The EMS | Control stops. The inverters keep the last output limit they were given until the EMS is back. |
| The whole machine, for example a reboot after an OS update | As above: the last output limit stays in force. See [while the appliance is down](appliance/overview.md#while-the-appliance-is-down). |

The Admin Console does change the EMS when you ask it to: it replaces the EMS
container during setup and upgrades, and it writes configuration when you apply
a change or restore a backup. Those are the only moments it affects control, and
each one waits for your confirmation.

## Where do I do what?

| I want to … | Go to |
| --- | --- |
| See what my system is doing right now | `:8090` → **Dashboard** → **Overview** |
| Understand why the EMS wrote a value | **Dashboard** → **Control** |
| Add, change or remove a device | **Admin** → **Settings & devices** → **Devices** |
| Update EMS and Admin | **Admin** → **Updates** → **Update to …** |
| Back up or restore the EMS | **Admin** → **Backups** |
| Update the operating system or the Appliance Manager | Appliance Manager (`:8088`) → **Updates** |
| Install, update, repair or roll back the Admin Console | Appliance Manager → **EMS Admin** |
| Change the network or WLAN of the Pi | Appliance Manager → **Network** |
| Copy backups off the Pi | Appliance Manager → **SSH & backup access** |
| Work from a terminal | `emsctl` — see the [CLI reference](../cli.md) |

## The command line

`emsctl` is the EMS's own command-line tool. It reads and changes the same
runtime state the Dashboard does: status, a full diagnosis, runtime settings
such as winter mode, and backups. In a Docker install it runs inside the EMS
container, for example `docker compose exec ems python3 emsctl.py status`. It is
optional; nothing in the browser needs it.

## Related

- [Project overview](project-overview.md) — what EMS SolarFlow does, feature by feature
- [Admin Console](admin-console.md) and its [step-by-step guides](admin/index.md)
- [EMS Dashboard guides](dashboard/index.md)
- [Appliance guides](appliance/index.md)
- [Architecture](../technical/architecture.md) — the technical boundaries behind this page

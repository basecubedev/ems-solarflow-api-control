# Architecture

The user-facing entry point is:

```bash
python3 ems-solarflow-api-control.py
```

The EMS keeps the operating model intentionally small:

```text
one start script, one static config
```

`config.json` remains the central static installation configuration.
`runtime-state.json` is not a second static config. It is mutable local runtime
state created and updated by the EMS and by `emsctl.py`.

The release template is standalone-first: normal Zendure `outputLimit` writes
are enabled, and required regulation/state reconciliation is enabled after local
configuration. This is a practical starting point for standalone operation, not
a universal safety profile; operators still need to review device limits, SOC
limits, Shelly readings, and installation-specific constraints.

## Authority and Single Source of Truth

Every authoritative project fact has one owner. Other components may validate,
orchestrate, cache or display that fact, but they do not become an independent
authority.

| Concern | Authority | Projection or proof only |
|---|---|---|
| Static device/system configuration and logical-device enabled state | `config/config.json`, validated by EMS/Core | Admin forms, previews and browser drafts |
| Mutable operator/runtime state | `data/runtime-state.json`, through EMS-owned validated writers | Admin and Dashboard displays |
| Running container, image and health state | Docker daemon inspection | Cached release selections |
| Desired deployment | Standard `docker-compose.yml` and canonical install paths | Temporary staging compose files |
| Control, validation, diagnostics and backup semantics | EMS/Core | Admin orchestration and UI wording |
| Guided workflow identity and transitions | Validated durable Admin workflow/transition records | Browser state, pollers, URLs and local storage |
| Workflow artifact cleanup-scope ownership | Validated durable claim, exact owner/workflow identity embedded in artifacts or sidecars, or canonical workflow-scoped path derived from the exact workflow ID | File existence, file name or known global location |
| Permission to delete an in-scope artifact | Exact ownership proof and canonical-path validation | Cleanup-scope membership alone |
| User-visible state | The corresponding backend authority above | browser/UI/cache projection only |

Changing API, Local MQTT or Zendure MQTT transport preserves the logical
device's enabled state; transport adapters do not own activation. A known path
or existing file likewise does not prove workflow ownership or safe deletion;
only a canonical workflow-scoped path derived from the exact workflow ID can be
an ownership proof.

The mandatory development process and safety rules for agents are maintained in
the canonical [agent rules](../developer/agent-rules.md).

## Code Structure

The entry script performs bootstrap and coordination only:

- CLI parsing
- config loading
- logging setup
- client construction
- runtime-state construction
- controller startup
- main loop handling

The implementation lives in internal modules under `ems/`.

This preserves the operational model of one start script and one static config
while avoiding a large monolithic source file.

### The device boundary

The controller regulates every device through the same contract
(`ems/device_contract.py`): it reads a device's telemetry (`fetch`) and what the
device can do this cycle (`capabilities`), allocates the total target by the
devices' limits and weights, and hands each one signed watts
(`dispatch_output_limit`: positive feeds the house, negative charges the
battery) behind the write gate its transport names (`control_gate`). A device
names its maker in `family`.

What only a Zendure device needs lives in `ems/zendure/`: how a signed target
becomes one `smartMode`/`acMode`/`outputLimit`/`inputLimit` write, the
capabilities read from what Zendure firmware reports, the AC role, the
firmware bypass and the device settings; its MQTT transport is
`ems/zendure_mqtt/`. The HTTP client (`ems/clients.py`), the MQTT client and
the simulated client are the Zendure implementations of the contract.

Each Zendure part of the controller is a mixin of `EMSController` in
`ems/zendure/`: the full-charge assist (`full_charge_assist.py`), the AC role
(`ac_role.py`), the state reconciliation of `minSoc`/`socSet`, the firmware
modes and the device settings (`device_state.py`), and the surplus export
handover (`grid_export.py`). The loop runs them only for a device whose
`family` is Zendure; a battery of another maker takes part in the allocation
and gets its watts, and nothing else (`docs/developer/developer.md`).

### Built-in MQTT broker and MQTT mapping

Owned by the Admin, not by the EMS: `admin/mqtt_broker.py` keeps
`config/mqtt/broker.json`, renders `<install>/mqtt/` and starts the compose
project `ems-mqtt` (containers `ems-mqtt-broker`, Mosquitto, and
`ems-mqtt-mapping`, the Admin image running `python -m mqtt_mapping`) beside
the EMS stack, which it never changes. The mapping service (`mqtt_mapping/`)
imports only the shared rules from `ems/` — the external catalog and
`ems/zendure_mqtt/payload_values.py` — and publishes the external-device
standard, so the EMS read path is unchanged and sees an ordinary local MQTT
profile. `ems/zendure_mqtt/builtin_broker.py` is the EMS's read-only view for
diagnose and backups.

## Runtime AC Mode Intent

The controller derives a runtime AC mode intent for each device before normal
output allocation. `ac_output` maps to Zendure `acMode=2` and allows normal
output regulation. `ac_input` maps to `acMode=1` and excludes the device from
normal `outputLimit` regulation.

`acMode` writes are owned by the runtime intent reconciler. Optional runtime AC
charge power is stored per device as `ac_charge_power_w` and is reconciled as
Zendure `inputLimit` only while the runtime role is `ac_input`. Without one the
role commands the device's charge ceiling (reported, else its model's rating,
capped by `max_charge_power_w`), resolved against each report, or `0` where
the model cannot charge from AC or no ceiling is known. Both values are compared
against current telemetry and written only when they differ, using the existing
runtime `/properties/write` path and the normal write gates.

A report without `acMode`, or with a value other than `1` or `2`, is an unknown
mode, not `0` (K10, owner decision 2026-10-12). Over an unknown mode only a role
the operator set in runtime state is written, for example
`emsctl device WR1 ac-mode output`; the per-cycle default `ac_output` claim and
the full-charge assist write nothing, and the controller logs `unknown_ac_mode`
once per device until the mode is known again.
The runtime role names older releases stored are rewritten once when the
runtime state loads, with a backup: `normal_output` becomes `ac_output`, and
`ac_input_charge` and `reserved` become `ac_input`, so an older blocked state
never becomes an output provider silently. Nothing else reads the old names.

`ac_charge_power_w` may remain in runtime-state while the role is `ac_output`;
it does not drive charging until the role becomes `ac_input`.

## Battery Full-Charge Assist

Battery full-charge assist is an optional controller lifecycle feature. It uses
`ems/state_store.py` and the core SQLite database configured by
`storage.state_database_path` ([storage.md](storage.md)); it does not depend on the
dashboard database.

The controller processes fresh device telemetry before capability filtering and
target calculation. Passive tracking records battery devices, last seen
firmware state, and `socLimit == 1` Max-SoC events. Active assist and restore
use the same safe write helpers as normal reconciliation: `socSet=1000` during
assist, current config `devices[].max_soc` during restore, and the existing
runtime AC intent reconciler for AC input/output mode transitions.

Completion is intentionally narrow: an active assist completes only when
firmware reports `socLimit == 1`. SOC percentage and configured `max_soc` are
not completion thresholds.

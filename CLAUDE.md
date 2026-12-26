# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Before planning, editing or committing, Claude Code **must** read and follow
[`docs/developer/agent-rules.md`](docs/developer/agent-rules.md). It is the
canonical project-wide rule set. The Claude-specific commands, architecture
orientation and tool instructions below supplement it and never replace it.

## What This Is

Local-first EMS (Energy Management System) controller for Zendure SolarFlow
battery/inverter systems. No YAML automation stack, no cloud dependency for
control decisions. It reads grid-meter load (Shelly / everHome EcoTracker /
Tasmota) and Zendure device telemetry, calculates a power target, and writes
`outputLimit` (and related state) back to Zendure devices via local HTTP API.

This software writes to real power hardware. Be conservative with changes to
control logic, write gates, and safety reconciliation — see "Safety Model"
below.

## Commands

Install deps:

```bash
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt
```

Compile check (run after any change to entry script / `ems/` / `emsctl.py` / `scripts/check_log_events.py`):

```bash
python3 -m py_compile ems-solarflow-api-control.py ems/*.py emsctl.py scripts/check_log_events.py
```

Self-test:

```bash
python3 -B ems-solarflow-api-control.py --self-test
```

Simulation (no hardware/network required):

```bash
python3 -B ems-solarflow-api-control.py --simulate --max-cycles 1
```

Replay a captured trace:

```bash
python3 -B ems-solarflow-api-control.py --replay /path/to/trace.jsonl --once
```

### Tests

Full suite:

```bash
pytest
```

Single file / single test:

```bash
pytest tests/test_pv_first_charge_balance.py
pytest tests/test_pv_first_charge_balance.py::test_some_case -v
```

Offline power-control regression tests (the required CI check, deterministic, no hardware/network):

```bash
pytest tests/ -m "simulation and power_control"
```

Targeted tiers — do not run the full suite for a localized change
(see [`docs/developer/testing.md`](docs/developer/testing.md)):

```bash
./scripts/test-fast.sh                # unit + contract, no Docker/browser/slow
./scripts/test-admin.sh authority     # one Admin functional area
./scripts/test-mqtt.sh
./scripts/test-pr.sh core             # one pull-request group
./scripts/test-pr.sh appliance        # the appliance group
./scripts/test-rc.sh --list           # the release-candidate gates
```

Markers (`pytest.ini`, `--strict-markers` is on) have two independent
dimensions. Execution level, exactly one per module: `unit`, `contract`,
`integration`, `e2e`; plus `docker`, `browser`, `slow`. Functional areas, any
number: `admin`, `setup`, `maintenance`, `workflow`, `authority`, `config`,
`mqtt`, `power_control`, `backup_restore`, `system_build`, `appliance`. `simulation`,
`regression` and `mqtt_release` remain for the existing gates. Classify a new
module with a module-level `pytestmark`; `tests/test_test_classification.py`
enforces the rules.

### Log validation

```bash
python3 scripts/check_log_events.py /tmp/ems-sim.log \
  --require startup \
  --require target_calculation
```

### emsctl (runtime-state CLI, safe to use during development)

```bash
python3 emsctl.py status
python3 emsctl.py diagnose
python3 emsctl.py diagnose --json
python3 emsctl.py diagnose --control
python3 emsctl.py diagnose --control-quality --sample-seconds 60
```

## Architecture

Operating model is intentionally minimal: **one start script, one static config.**

```bash
python3 ems-solarflow-api-control.py
```

- `config.json` — static installation config (versioned template: `config.template.json`).
- `data/runtime-state.json` — mutable runtime/operator state, created and
  updated by the EMS, `emsctl.py`, the dashboard, the Admin console and the
  scheduler through `ems/runtime_commands.py`. It holds the operating settings
  (`OPERATION_SETTING_PATHS`, `OPERATION_DEVICE_KEYS`), `config.json` the
  installation and the hard power limits; every setting lives in one of the two
  (`docs/developer/settings-operation-store.md`).

The entry script (`ems-solarflow-api-control.py`) only does bootstrap/coordination:
CLI parsing, config loading, logging setup, client construction, runtime-state
construction, controller startup, main loop. All real implementation lives in `ems/`.

### Module layout (`ems/`)

- `config.py` — config loading, safe parsing, runtime mode helpers
- `logging_utils.py` — structured `event=...` logging setup
- `models.py` — telemetry/capability dataclasses
- `clients.py` — HTTP, Zendure and grid-meter clients
- `grid_reading.py` — a grid reading with the identity of its measurement, so the controller regulates once per reading however many cycles a cached meter repeats it; import-side-effect-free
- `write_dead_time.py` — what a grid reading cannot show yet of the power the EMS wrote: the targets sent after it arrived, which correct it, and the optional dead time after a write in which a reading is held; import-side-effect-free
- `sml.py` — SML 1.04 telegram decoder (frame CRC, list entries, signed grid power) for meters read over their IR port; import-side-effect-free
- `tibber_pulse.py` — Tibber Pulse IR bridge as an experimental grid meter: a cached background reader that takes the bridge's `/ws` stream and polls only as the fallback, never both at once; the control loop never waits on it; import-side-effect-free
- `runtime_state.py` — mutable runtime-state read/write
- `runtime_devices.py` — which runtime-state entry a device's config entry owns (serial, else name) and what a new one starts with; every device the EMS can control keeps one, switched on or off, until it leaves `config.json`; the EMS and the Admin join entries through it; import-side-effect-free
- `paced_battery.py` — the worker a battery of another maker shares: the loop reads its last status and queues targets, the worker polls, paces, renews and hands the battery back to its own mode when the EMS may no longer command it and on a stop; a maker's module adds how it reads, sends and hands back; import-side-effect-free
- `marstek.py` — a Marstek Venus battery over the Marstek Local API (UDP JSON-RPC): read always, controlled only with `capabilities.write_output_limit` and `allow_marstek_control_writes` (off by default); one paced worker per device, `Passive` targets with a countdown, handed back to `Auto` when the EMS may no longer command it and on a stop, only read while the gate is shut; experimental, signs per the community reading; import-side-effect-free
- `anker.py` — an Anker SOLIX battery (Solarbank Max AC, Max, XE AC, XE, Solarbank 4 E5000 Pro) over Modbus TCP with Anker's published register map: read always, controlled only with `capabilities.write_output_limit` and `allow_anker_control_writes` (off by default); sets third-party control (10064 = 3) and writes the signed setpoint (10071), handed back with setpoint 0 and the mode it found when the EMS may no longer command it and on a stop; the battery has no timeout of its own; its link writes only those two registers; experimental, untested on hardware; import-side-effect-free
- `device_contract.py` — what the control loop asks of a device it controls, whatever its maker: telemetry, capabilities, signed watts behind its write gate, the bookkeeping of a charge the EMS commanded; `family` names the maker, a device that names none is a Zendure device; import-side-effect-free
- `zendure/` — what the EMS knows and does only for a Zendure device (the controller runs it only for a device of the Zendure family); the controller's Zendure parts are mixins of `EMSController` here: `full_charge_assist.py`, `ac_role.py`, `device_state.py` (`minSoc`/`socSet`, firmware modes, device settings), `grid_export.py` (surplus export handover); further: `power_command.py` (a signed target as one `smartMode`/`acMode`/`outputLimit`/`inputLimit` write), `capabilities.py` (what the device can do, read from what its firmware reports), and the three modules below
- `zendure/runtime_intents.py` — runtime AC mode intent (`ac_output`/`ac_input`) reconciliation
- `target_control.py` — target/output calculation (core control math); a device's capabilities come from the device (`ems/device_contract.py`), a Zendure device's from `zendure/capabilities.py`
- `controller.py` — main EMS control loop, ties everything together (largest module)
- `winter_policies.py` — winter policy registry and device energy classes; import-side-effect-free, read by catalog, Admin and controller
- `winter_reserve.py` — per-device winter decisions (daily minSoc step, follow, PV-first export hold)
- `state_store.py` — SQLite store backing battery full-charge assist (and dashboard stats)
- `simulation.py` — simulation, replay, preflight, self-test helpers
- `diagnostics.py` — read-only `diagnose` service layer (versioned contract); imported by both `emsctl.py` and the dashboard
- `diagnostics_section.py` — the `diagnostics` section: the log settings (`log_level`, `log_buffer_lines`, `log_redaction`, which older configs kept in `system` and `dashboard` and the start and the config upgrade move) and the frost recorder's two operating values; import-side-effect-free
- `control_status.py` — per-cycle live control snapshot (`control-status.json` beside runtime-state) that `diagnose --control` reads; non-authoritative, never raises into the loop
- `frost_recorder.py` — while a battery is cold (pack ≤ 2 °C, or too cold, heating or error reported), what the device reported and every write the EMS sent it over the local API, change-only, in `frost-trace.jsonl` (≤ 2 MB plus one older file); on by default (`diagnostics.frost_recorder`), placed by `storage.frost_trace_location` (`ram` = a private `/dev/shm` directory, the default; `disk` = `data/diagnostics/`; `path` = `storage.frost_trace_dir`), a trace found elsewhere moved there; the support bundle carries it; never raises into the loop; import-side-effect-free
- `device_fingerprints.py` — one fingerprint per device entry of `config.json`; the EMS writes those it read at start into the control snapshot, the Admin compares them with the file as saved (`admin/ems_device_states.py`); import-side-effect-free
- `paths.py` — shared project-path resolvers (`BASE_DIR`, `resolve_*_path`); import-side-effect-free
- `runtime_commands.py` — the one command path for runtime-state edits (whitelist, validators, emsctl-named commands); emsctl, the dashboard, the Admin console and the scheduler all write through it
- `zendure/device_settings.py` — light, fan, buzzer and battery heating: the settings the operator can hand to the EMS and the one reconciler that keeps them (state gates, off is off, local API only)
- `zendure/surplus_export.py` — a full device's firmware bypass (`gridReverse = 1`, `outputLimit` ignored) allowed only while another device can AC-charge its PV, refused otherwise; the bypass device is told its house share and kept out of the charge it fed; import-side-effect-free
- `file_io.py` — the cross-process file lock, atomic write and file signature that `runtime-state.json` and `schedules.json` share
- `scheduler.py` — fires due schedule switch points through `runtime_commands`; `schedule_store.py` (`schedules.json`), `schedule_model.py`, `schedule_recurrence.py`, `schedule_actions.py`, `schedule_text.py` and `schedule_cli.py` (`emsctl schedule`) around it; see `docs/scheduler.md`

Edit the smallest relevant module rather than the entry script or `controller.py`
when the change is localized (e.g. target math → `target_control.py`, runtime
state shape → `runtime_state.py`).

### Raspberry Pi Appliance (`appliance/`)

A second product in this repository, and the largest new subsystem: a Debian
package plus systemd units that manage a Raspberry Pi host running the EMS in
Docker. It is not part of the EMS control loop and must not import from `ems/`.

- Two processes, one privilege boundary: an unprivileged web service
  (`web.py`, the console built into `static/modern/`) talks over a unix socket to a root agent
  (`agent.py`, `commands.py`) that executes an allowlisted set of operations.
  The allowlist is enforced on the agent side (`protocol.py`,
  `operation_schema.py`); reaching that socket as an allowed uid is an
  appliance-takeover capability.
- The operating system is patched in place by `apt`. There is no second copy
  and nothing rolls back by itself, so a failed OS upgrade is recovered by
  re-flashing and restoring a backup — which is why `packages.py`'s blockers
  and the backup path matter more here than they look.
- Release trust (`release_trust.py`, `release_attestation.py`,
  `artifact_trust.py`) is fail-closed by design. Do not weaken a verification
  path to make a gate pass.
- The Appliance Manager updates itself as a signed `.deb`
  (`manager_update.py`, `manager_releases.py`, `manager_retention.py`,
  `manager_install.py`, `manager_verify.py`), never on a timer and always on an
  operator's button, with an older package installable as readily as a newer
  one. Three properties are not negotiable: `dpkg` runs from its own systemd
  unit rather than the agent's cgroup, every refusal happens before it runs,
  and the reverter is a copy taken out of the *outgoing* package. **Doing
  nothing commits an install here**, so the deadline in `manager_verify.py` is
  the only thing standing in for a way back, and it is software rather than
  firmware. Read `docs/appliance/adr/manager-self-update.md` before touching
  any of it.
- One image, three boards: `image_shape.py` and
  `rpi_image_gen.HARDWARE_PROFILES` are the one table. `grow-root.sh` is the
  only thing in this project that repartitions anything, it runs once on a
  freshly imaged card, and it is gated on `ems-appliance image-check`.
- `persistent_state.RETIRED_SCHEMAS` may be added to only by removing a state
  format, never by adding one. Dropping an axis makes the next package
  uninstallable on every appliance that recorded it.
- Thinly confirmed on physical hardware. One Pi 3B+ has booted the image, grown
  its root, come up, and taken five manager upgrades in place; its armed
  deadline has decided twice, `confirmed` once and `revert_failed` once (a
  socket-activated sshd failed both packages' postinst). No revert has
  succeeded, and nothing is proven about EMS or InfluxDB on a board, or about
  any other model.
  `docs/appliance/hardware-validation.md` is the authority on what has and has
  not been proven; never upgrade a claim there without the evidence it names.

Compile check and tests:

```bash
python3 -m py_compile appliance/*.py
pytest tests/ -k appliance -m "not docker and not browser and not slow"
npx playwright test --config=playwright.appliance.config.ts
```

`emsctl.py` is a separate large CLI for safe runtime-state edits and diagnostics
(`status`, `device ...`, `system ...`, `winter`, `diagnose ...`,
`dashboard set-password`). The `diagnose` service layer
(`run_install_diagnosis`, `run_deep_diagnosis`, `run_hardware_diagnosis`,
`run_control_diagnosis`, `run_control_quality_diagnosis` — all read-only, reuse
the same data path as the CLI) lives in `ems/diagnostics.py`; `emsctl.py` keeps
the thin CLI wrappers (`handle_diagnose_command`, arg parsing) and re-exports the
service functions. `ems/diagnostics.py` is import-side-effect-free and must never
import `emsctl` (so the dashboard can import it directly).

### Control pipeline (per loop, see `docs/technical/control-logic.md`)

1. Reload `runtime-state.json` if changed, then apply the schedule's due switch points as runtime values (`scheduler.py`)
2. Read Shelly/EcoTracker/Tasmota house load
3. Read Zendure telemetry
4. Detect runtime capabilities
5. Run state reconciliation when due
6. Detect strict night/minSoc idle
7. Stabilize total target (`commanded_total_w` + filtered load, deadbands, ramps, filtering)
8. Allocate target across devices (PV-first, pv_priority_factor)
9. Apply device ramp/limits, `min_output_limit`, deadband
10. Write `outputLimit` only behind safety gates

### Runtime AC mode intent

Each device gets a runtime AC role: `ac_output` (`acMode=2`, normal output
regulation) or `ac_input` (`acMode=1`, excluded from output regulation, may
carry `ac_charge_power_w` reconciled as `inputLimit`). *State reconciliation*
writes of `acMode`/`inputLimit` are owned exclusively by the runtime intent
reconciler in `zendure/runtime_intents.py` — don't add a second writer. The role names
releases before 2026-06-14 stored (`normal_output`, `ac_input_charge`,
`reserved`) are rewritten once when the runtime state loads; nothing else reads
them.

The AC-charging power command is the one other path that sets `acMode`, and it
does so atomically together with `outputLimit`/`inputLimit` (a direction change
is one write, see `ems/zendure/power_command.py`). The two never both write: a claim
whose `desired_ac_mode` is `None` means "the power command owns this device's
direction", and the reconciler skips it. `regulator_charge_intent` (priority
100) raises that claim while the regulator charges a device, and
`firmware_charge_intent` (50) does the same for a charge the firmware started.
Without such a claim the per-cycle default `ac_output` claim makes the
reconciler write `acMode=2` against the power command's `acMode=1`, once per
loop.

### Battery full-charge assist

Optional controller lifecycle feature using `ems/state_store.py` (own SQLite
DB, configured via `battery_full_charge_assist.state_database_path`,
independent of the dashboard DB). Tracks `socLimit == 1` Max-SoC events;
completion requires firmware-reported `socLimit == 1` exactly (SOC % and
configured `max_soc` are not completion thresholds). Assist/restore reuse the
normal safe write helpers and the runtime AC intent reconciler.

## Safety Model (see `docs/user/safety.md`)

Runtime `outputLimit` writes share the precondition `dry_run=false`,
`simulation_mode=false`, not replay, then require the named gate for the device's
transport: API/local-HTTP → `allow_hardware_writes=true`; local MQTT broker →
`allow_mqtt_local_control_writes=true`; Zendure cloud MQTT →
`allow_mqtt_zendure_control_writes=true`; Marstek Venus over its Local API →
`allow_marstek_control_writes=true`; Anker SOLIX over Modbus TCP →
`allow_anker_control_writes=true`; the last two default off (experimental).
The three Zendure gates default on
(`RELEASE_WRITE_GATE_DEFAULTS`): the template, config upgrade and normal
runtime loading resolve missing gate keys to the same release defaults, while
the simulation/replay safe config and template placeholder safety force every
gate off. Whether a transport actually writes is decided by configuration
presence: per-device `write_output_limit` opt-in, broker host, API key. Some
hardware generations are not yet validated on physical hardware (see
`docs/user/supported-setups.md`). Writes dispatch through `dev.write_output_limit()` and
`cfg.control_writes_allowed(dev.control_gate)`; MQTT control lives in
`ems/zendure_mqtt/` (`control.py`, `device_client.py`, `control_runtime.py`,
`write_topics.py`).

State reconciliation writes (`minSoc`, `socSet`, `smartMode`, `gridOffMode`,
full-charge-assist `socSet`/`acMode`/`inputLimit`, the device settings
`lampSwitch`/`Fanmode`/`Fanspeed`/`buzzerSwitch`/`autoHeat`, the surplus
export's `gridReverse`)
additionally require `allow_state_reconciliation_writes=true` and control
switched on (system and device: off is off, see `device_state_writes_allowed`),
and are API-only (MQTT control devices are output-only,
`supports_state_reconciliation=False`). One exception, like the command that
ends a charge the EMS started: an export the EMS allowed (`gridReverse = 1`) is
refused once more behind the write gates alone when control or the device is
switched off, after failed cycles and on every clean stop
(`grid_export_end_allowed`).

The EMS must not run in parallel with another controller writing Zendure
`outputLimit`.

## Diagnose Contract (see `docs/developer/developer.md`)

`emsctl.py diagnose --json` is a versioned public contract
(`schema_version`, `diagnosis.{status,sections,metrics,root_causes,warnings,errors}`).
Root causes use a stable shape: `{code, severity, title, message, suggested_next_check}`
with `severity` in `info|warning|error` and lowercase underscore-separated `code`.
Support bundle (`diagnose --support-bundle`) has a fixed file list
(`diagnosis.json`, `control-diagnostics.json`, `control-quality.json`,
`redacted-config.json`, `runtime-state.json`, `frost-trace.jsonl`,
`bundle-metadata.json`, plus `.txt` variants). Bump `schema_version`/`bundle_version` and add/update
contract tests for any incompatible change to these.

## Dashboard UI Work

The dashboard, the Admin console and the Appliance Manager are Svelte 5 + Vite
front ends built from the shared design system in `frontend/shared/`: the
Modern dashboard (`frontend/dashboard-modern/`, served at the dashboard's `/`),
the Modern Admin console (`frontend/admin-modern/`, served at the Admin
server's `/`) and the Modern Appliance Manager (`frontend/appliance-modern/`,
served at the Manager's `/`). Their Classic front ends have been removed, and
with v0.11.0 their old addresses answer nothing. Do not introduce a new visual
system. Read `docs/developer/dashboard-modern-style-guide.md` first, and commit
every source change together with the output of `npm run build:dashboard-modern`,
`npm run build:admin-modern` and/or `npm run build:appliance-modern`
(`npm run build:modern` builds all three).

## Documentation Index

Docs are split by audience under `docs/` (see `docs/README.md` for the full
map): user docs in `docs/user/`, technical reference in `docs/technical/`,
developer docs in `docs/developer/`. Notably `technical/architecture.md`,
`technical/control-logic.md`, `technical/control-flow.md`,
`technical/runtime-state.md`, `technical/configuration.md`, `user/safety.md`,
`winter-mode.md`, `dashboard.md`, `cli.md`, `developer/development.md`,
`developer/developer.md`. Admin docs: `user/admin-console.md` (overview),
`user/admin-setup.md` (new-system flow), `user/admin-maintenance.md`
(manage-existing-system flow), `user/admin-backup-restore.md` (Admin
backup/restore workflow), `technical/admin-architecture.md` (architecture
rules), and `technical/admin-discovery.md` (full Admin reference).
Update the relevant doc when changing behavior described there.

<!-- The block below was written by GitNexus. `scripts/gitnexus-project` passes
     --skip-agents-md, so GitNexus no longer rewrites it. Since 2026-11-23 (owner's
     decision) it holds only the project name and the rules that bind every
     session; the full tool reference is docs/developer/code-intelligence.md. -->
<!-- gitnexus:start -->
# GitNexus — Code Intelligence

This project is indexed by GitNexus as **ems-solarflow-api-control**.

- **MUST run `impact` (upstream) before editing a function, class or method**,
  report its blast radius, and **warn the owner on HIGH or CRITICAL** risk.
- **MUST run `detect_changes` before committing** (against `main` for a branch).
- Explore flows with `query` and `context`. Rename only through the call graph
  (GitNexus `rename`) or the language server (Serena `rename_symbol`), never by
  find-and-replace; `impact` first either way.
- Stale index: `scripts/gitnexus-project analyze --force` (agent-rules §13),
  never `analyze` directly, which would rewrite this block.

Tools, resources and CLI: [docs/developer/code-intelligence.md](docs/developer/code-intelligence.md).
<!-- gitnexus:end -->

# Serena — Language-Server Intelligence

Serena runs a Python language server over the working tree; it activates itself
from the working directory and keeps its state in `.serena/` (git-excluded).
GitNexus answers "what does this touch" from its last index; Serena answers
"what is this right now". After editing a symbol, trust Serena over GitNexus
until the index is re-analyzed. Read a large module through
`get_symbols_overview` and `find_symbol` rather than whole, `ems/controller.py`
and `emsctl.py` above all. Neither tool authorizes a
write-gate change. Which tool answers which question:
[docs/developer/code-intelligence.md](docs/developer/code-intelligence.md).

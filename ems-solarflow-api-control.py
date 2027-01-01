# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
import argparse
import logging
import os
import signal
import sys
import time
from datetime import datetime, timezone

from ems import config as cfg
from ems import paths
from ems import storage as storage_mod
from ems import time_zone
from ems.clients import (
    GRID_METER_READY_SECONDS,
    ZendureClient,
    close_grid_meter_client,
    create_grid_meter_client,
    create_session,
    wait_for_grid_meter,
)
from ems.control_status import ControlStatusWriter
from ems.frost_recorder import build as build_frost_recorder
from ems.pv_input_watch import PvInputWatch
from ems.pv_inputs import unused_pv_inputs
from ems.controller import EMSController
from ems.e3dc_runtime import E3dcSessions
from ems.sunspec import SunSpecLinks
from ems.anker import AnkerSolix, build_anker_device_runtime
from ems.marstek import MarstekVenus, build_marstek_device_runtime
from ems.read_only_devices import build_read_only_devices, combine_read_only_devices
from ems.device_identity import broker_sources_from_config
from ems.zendure.device_settings import offered_by_device
from ems.logging_utils import log_event, setup_logging
from ems.runtime_commands import LiveValidationContext
from ems.file_io import FileLockTimeout
from ems.runtime_state import build_runtime_defaults, move_runtime_state_into_data, start_runtime_state
from ems.schedule_store import ScheduleStore
from ems.scheduler import Scheduler, local_zone
from ems.simulation import (
    built_in_simulation_frames,
    load_replay_frames,
    run_frames,
    run_live_preflight,
    run_self_tests,
)
from ems.winter_reserve import build_winter_store
from ems.zendure_mqtt.config_entries import (
    duplicate_device_name_startup_error,
    duplicate_zendure_identity_startup_error,
)

# =====================
# CLI
# =====================


def parse_args():
    parser = argparse.ArgumentParser(
        description="Local Zendure SolarFlow EMS controller"
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Read live telemetry and calculate targets without hardware writes"
    )
    parser.add_argument(
        "--config",
        help="Path to config file"
    )
    parser.add_argument(
        "--simulate",
        action="store_true",
        help="Run deterministic built-in simulation without hardware access"
    )
    parser.add_argument(
        "--replay",
        help="Replay a JSONL runtime trace without hardware access"
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run one loop iteration and exit"
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=0,
        help="Run for this many seconds and then exit"
    )
    parser.add_argument(
        "--max-cycles",
        type=int,
        default=0,
        help="Run for this many EMS cycles and then exit"
    )
    parser.add_argument(
        "--preflight",
        action="store_true",
        help="Read telemetry and validate live-test prerequisites without control writes"
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run local helper tests without hardware access"
    )

    return parser.parse_args()


def install_stop_signal_handlers():
    """Let a stop signal unwind the loop instead of killing the process.

    Python's default SIGTERM action terminates immediately: no exception is
    raised, so ``finally`` never runs. That is how every Docker-first
    installation is stopped -- ``docker stop``, ``docker compose down``,
    ``systemctl stop`` all send SIGTERM -- and the loop's ``finally`` is what
    returns a device the EMS put into AC charge, closes the grid-meter client,
    and stops the InfluxDB writer and the MQTT runtimes. Without a handler the
    documented "clean shutdown" only ever happened on Ctrl-C, which raises
    KeyboardInterrupt and does unwind.

    Raising SystemExit from the handler makes a stop signal behave the way Ctrl-C
    already did. It is a BaseException, so an ``except Exception`` around the
    loop cannot swallow it.

    Returns a record of which signal stopped the loop, because the two kinds of
    stop want different things from a running AC charge -- see the ``finally``
    in :func:`main`.
    """

    stopped_by = {"signal": None}

    def _stop(signum, _frame):
        name = getattr(signal.Signals(signum), "name", signum)
        stopped_by["signal"] = name
        log_event(logging.INFO, "ems_stop_signal", signal=name)
        raise SystemExit(0)

    for name in ("SIGTERM", "SIGHUP"):
        handled = getattr(signal, name, None)
        if handled is None:
            continue
        try:
            signal.signal(handled, _stop)
        except (OSError, ValueError):
            # Not the main thread, or the platform has no such signal. The loop
            # still exits on its own conditions; only the unwind is lost.
            log_event(logging.DEBUG, "ems_stop_signal_unavailable", signal=name)

    return stopped_by


def report_storage(*, live_start, runtime_state=None):
    """Log where every write target goes and what the memory holds; warn for a target that must survive a reboot but is written to RAM, a RAM disk that may take too much of the memory or is nearly full, and a memory nearly used up; at a live start remove the live files an older release wrote elsewhere (docs/technical/storage.md)."""

    try:
        _report_storage(live_start, runtime_state)
    except Exception as exc:
        log_event(logging.WARNING, "storage_report_failed", error=exc)


def _report_storage(live_start, runtime_state=None):
    targets = cfg.storage_paths(runtime_state)
    log_event(logging.INFO, "storage_paths", **{key: path for key, path in targets.items() if path})
    written = {key: path for key, path in targets.items() if path and key in storage_mod.written_targets(cfg.CONFIG)}
    for target, path, filesystem in storage_mod.volatile_targets(written):
        log_event(
            logging.WARNING,
            "storage_volatile",
            target=target.key,
            path=path,
            filesystem=filesystem,
            lost_at_reboot=target.loss,
        )
    for level, code, message, details in storage_mod.ram_findings(written):
        log_event(
            logging.WARNING if level == "warning" else logging.INFO,
            "memory_status" if code == "memory" else code,
            message=message,
            **details,
        )
    if live_start:
        removed = paths.retire_legacy_live_files(
            cfg.runtime_state_path(),
            paths.resolve_data_dir(base_dir=cfg.BASE_DIR),
            targets["live_dir"],
            install_root=cfg.BASE_DIR,
        )
        if removed:
            log_event(logging.INFO, "legacy_live_files_removed", paths=",".join(removed))


def main():
    args = parse_args()
    base_dir = os.path.dirname(os.path.abspath(__file__))
    data_dir = paths.resolve_data_dir(base_dir=base_dir)
    zone, zone_source = time_zone.chosen_zone(
        time_zone.read_config(paths.resolve_config_path(args.config, base_dir=base_dir)), data_dir
    )
    if zone:
        time_zone.apply_zone(zone)
    cfg.initialize(args, base_dir)
    loaded_zone, loaded_source = time_zone.chosen_zone(cfg.CONFIG, data_dir)
    if loaded_zone and loaded_zone != zone:
        time_zone.apply_zone(loaded_zone)
    zone, zone_source = (loaded_zone, loaded_source) if loaded_zone else (zone, zone_source)
    setup_logging(cfg.LOG_LEVEL)
    log_event(logging.INFO, "time_zone", zone=zone or os.environ.get("TZ") or "localtime", source=zone_source)
    written = (cfg.CONFIG.get("system") or {}).get("timezone") if isinstance(cfg.CONFIG.get("system"), dict) else None
    if isinstance(written, str) and written.strip() and not time_zone.zone_name(written):
        log_event(logging.WARNING, "time_zone_invalid", value=written[:80])

    dashboard_enabled = cfg.safe_bool(cfg.DASHBOARD_CONFIG.get("enabled", False), False)
    if dashboard_enabled:
        # Install the in-memory log ring buffer right after logging is set up so
        # the dashboard log viewer captures output from startup onward.
        from ems.log_buffer import install_log_buffer

        install_log_buffer(
            capacity=cfg.DIAGNOSTICS_CONFIG["log_buffer_lines"]
        )

    log_event(
        logging.INFO,
        "startup",
        dry_run=cfg.DRY_RUN,
        simulation=cfg.SIMULATION_MODE,
        replay=bool(args.replay),
        allow_hardware_writes=cfg.ALLOW_HARDWARE_WRITES,
        allow_state_reconciliation_writes=cfg.ALLOW_STATE_RECONCILIATION_WRITES
    )

    if args.self_test:
        sys.exit(0 if run_self_tests() else 2)

    if cfg.SIMULATION_MODE and not args.replay:
        run_frames(built_in_simulation_frames(), "built_in_simulation")
        sys.exit(0)

    if args.replay:
        try:
            replay_frames = load_replay_frames(args.replay)
        except Exception as e:
            log_event(
                logging.ERROR,
                "replay_load_error",
                source=args.replay,
                error=e
            )
            sys.exit(1)

        run_frames(replay_frames, args.replay)
        sys.exit(0)

    # A physical Zendure device must be configured only once. Refuse to start
    # rather than let two entries (e.g. an API device and an MQTT telemetry
    # entry for the same serial) drive conflicting state.
    duplicate_identity = duplicate_zendure_identity_startup_error(
        cfg.CONFIG.get("devices"),
        broker_sources=broker_sources_from_config(cfg.CONFIG),
    )
    if duplicate_identity:
        log_event(
            logging.ERROR,
            "startup_abort",
            reason="duplicate_zendure_device_identity",
            **duplicate_identity,
        )
        sys.exit(1)

    # Device names are the runtime identity key for controller state,
    # runtime-state.json and history: two active devices sharing a name would
    # silently merge, so refusing to start is the safe behavior.
    duplicate_name = duplicate_device_name_startup_error(cfg.CONFIG.get("devices"))
    if duplicate_name:
        log_event(
            logging.ERROR,
            "startup_abort",
            reason="duplicate_device_name",
            **duplicate_name,
        )
        sys.exit(1)

    session = create_session()

    devices = [
        ZendureClient(
            d["name"],
            d["ip"],
            d["sn"],
            session,
            hardware_profile=d.get("hardware_profile"),
            **cfg.device_client_settings(d),
        )
        for d in cfg.http_control_device_configs()
    ]

    # An unsafe, unmigrated MQTT control config must not be silently rewritten at
    # startup: refuse to run the control runtime and point the operator at the
    # EMS-owned migration (emsctl config migrate-zendure-mqtt). Telemetry-only and
    # already-pinned control devices never block.
    from ems.zendure_mqtt.migration import (
        zendure_mqtt_control_migration_startup_error,
    )

    migration_required = zendure_mqtt_control_migration_startup_error(cfg.CONFIG)
    if migration_required and not (
        cfg.SIMULATION_MODE or args.replay
    ):
        log_event(
            logging.ERROR,
            "startup_abort",
            reason=migration_required["code"],
            control_devices_needing_migration=migration_required["count"],
        )
        sys.exit(1)

    # Write-capable Zendure MQTT devices join the same control loop as HTTP
    # devices. Publishing is additionally guarded by the MQTT write gates.
    zendure_mqtt_control_runtime = None
    from ems.zendure_mqtt.control_runtime import (
        MqttControlStartupError,
        build_zendure_mqtt_control_runtime_or_abort,
    )

    try:
        zendure_mqtt_control_runtime = build_zendure_mqtt_control_runtime_or_abort(
            cfg.CONFIG
        )
    except MqttControlStartupError as e:
        # MQTT control is configured but its runtime could not be built. Aborting
        # is safer than silently running with fewer controllable inverters than
        # configured.
        log_event(
            logging.ERROR,
            "startup_abort",
            reason="mqtt_control_runtime_build_failed",
            error=e.__cause__ or e,
        )
        sys.exit(1)

    if zendure_mqtt_control_runtime is not None:
        accepted = len(zendure_mqtt_control_runtime.devices)
        rejected = zendure_mqtt_control_runtime.rejected
        configured = accepted + len(rejected)
        # An enabled but invalid control device must not be silently skipped:
        # starting with fewer controllable inverters than configured is unsafe.
        if rejected:
            codes = sorted(
                {
                    issue["code"]
                    for entry in rejected
                    for issue in entry.issues
                    if issue.get("code")
                }
            )
            log_event(
                logging.ERROR,
                "startup_abort",
                reason="invalid_mqtt_control_device",
                configured_control_devices=configured,
                accepted_control_devices=accepted,
                rejected_control_devices=len(rejected),
                issue_codes=",".join(codes),
            )
            sys.exit(1)
        if zendure_mqtt_control_runtime.devices:
            zendure_mqtt_control_runtime.start()
            devices = devices + zendure_mqtt_control_runtime.devices
            log_event(
                logging.INFO,
                "zendure_mqtt_control_runtime",
                configured_control_devices=configured,
                accepted_control_devices=accepted,
                rejected_control_devices=len(rejected),
            )

    paced_batteries = [
        MarstekVenus(cfg.marstek_device_settings(d), controlled=True)
        for d in cfg.marstek_controller_configs()
    ]
    paced_batteries += [
        AnkerSolix(cfg.anker_device_settings(d), controlled=True)
        for d in cfg.anker_controller_configs()
    ]
    for paced_battery in paced_batteries:
        paced_battery.start()
    devices = devices + paced_batteries

    if not devices:
        log_event(logging.ERROR, "startup_abort", reason="no_devices")
        sys.exit(1)

    e3dc_sessions = E3dcSessions()
    sunspec_links = SunSpecLinks()
    try:
        shelly = create_grid_meter_client(
            cfg.GRID_METER_CONFIG,
            session,
            e3dc_sessions=e3dc_sessions,
            sunspec_links=sunspec_links,
        )
    except ValueError as exc:
        log_event(logging.ERROR, "startup_abort", reason="grid_meter_invalid", error=exc)
        e3dc_sessions.close()
        sunspec_links.close()
        if zendure_mqtt_control_runtime is not None:
            zendure_mqtt_control_runtime.stop()
        sys.exit(1)
    read_only_devices = combine_read_only_devices(
        build_read_only_devices(cfg.CONFIG.get("devices"), e3dc_sessions=e3dc_sessions, sunspec_links=sunspec_links),
        build_marstek_device_runtime(cfg.CONFIG.get("devices"), control_open=cfg.ALLOW_MARSTEK_CONTROL_WRITES),
        build_anker_device_runtime(cfg.CONFIG.get("devices"), control_open=cfg.ALLOW_ANKER_CONTROL_WRITES),
    )

    if args.preflight:
        ok = run_live_preflight(devices, shelly)
        close_grid_meter_client(shelly)
        e3dc_sessions.close()
        sunspec_links.close()
        sys.exit(0 if ok else 2)

    if not wait_for_grid_meter(shelly):
        log_event(
            logging.WARNING,
            "grid_meter_not_ready",
            provider=getattr(shelly, "provider", None),
            waited_seconds=GRID_METER_READY_SECONDS,
        )

    if cfg.runtime_state_moves_into_data():
        try:
            moved_to = move_runtime_state_into_data(cfg.BASE_DIR)
        except (OSError, FileLockTimeout) as exc:
            log_event(logging.WARNING, "runtime_state_move_skipped", reason=str(exc))
        else:
            if moved_to:
                log_event(logging.INFO, "runtime_state_moved_into_data", path=moved_to)
    runtime_state = start_runtime_state(
        cfg.runtime_state_path(),
        build_runtime_defaults(devices, cfg.ZENDURE_CONFIG),
        cfg.config_path(),
        cfg.runtime_defaults_revision(),
        placeholder_start=bool(cfg.template_placeholder_paths(cfg.CONFIG)),
    )
    cfg.move_startup_operating_values(
        runtime_state.data, runtime_state.save_unless_changed, loaded=not runtime_state.load_failed
    )
    report_storage(live_start=cfg.START_MAY_MOVE_RUNTIME_STATE, runtime_state=runtime_state)
    runtime_validation = LiveValidationContext(cfg.config_path(), cfg.CONFIG, runtime_state)
    schedule_zone = local_zone()
    schedule_store = ScheduleStore(paths.resolve_schedules_path(cfg.runtime_state_path()))
    schedule_devices = cfg.device_identities([dev.name for dev in devices])
    scheduler = None
    if not cfg.SIMULATION_MODE and not getattr(args, "replay", None):
        scheduler = Scheduler(
            schedule_store,
            runtime_state,
            zone=schedule_zone,
            validation_context=runtime_validation,
            devices=schedule_devices,
        )

    dashboard_store = None

    if cfg.safe_bool(
        cfg.DASHBOARD_CONFIG.get("enabled", False),
        False
    ):
        try:
            from dashboard.schedule_api import ScheduleApi
            from dashboard.server import start_dashboard_server
            from dashboard.sqlite_store import DashboardStore
            from ems.log_buffer import get_log_buffer
            from ems.paths import resolve_dashboard_socket_path, resolve_data_dir

            dashboard_store = DashboardStore(
                cfg.dashboard_database_path(),
                retention_hours=cfg.safe_int(
                    cfg.DASHBOARD_CONFIG.get("history_hours", 48),
                    48,
                    minimum=1
                ),
                energy_savings=cfg.ENERGY_SAVINGS_CONFIG
            )
            dashboard_port, dashboard_tls = cfg.dashboard_endpoint(cfg.DASHBOARD_CONFIG)
            start_dashboard_server(
                dashboard_store,
                host=str(cfg.DASHBOARD_CONFIG.get("host", "0.0.0.0")),
                port=dashboard_port,
                runtime_state=runtime_state,
                auth_file=cfg.dashboard_file_path(
                    "auth_file",
                    "config/dashboard-auth.json"
                ),
                ssl_enabled=dashboard_tls,
                ssl_cert_file=cfg.dashboard_file_path(
                    "ssl_cert_file",
                    "config/dashboard.crt"
                ),
                ssl_key_file=cfg.dashboard_file_path(
                    "ssl_key_file",
                    "config/dashboard.key"
                ),
                ssl_auto_generate=cfg.safe_bool(
                    cfg.DASHBOARD_CONFIG.get("ssl_auto_generate", True),
                    True
                ),
                base_dir=base_dir,
                config_path=cfg.config_path(),
                runtime_state_path=cfg.runtime_state_path(),
                log_buffer=get_log_buffer(),
                log_redaction=cfg.DIAGNOSTICS_CONFIG["log_redaction"],
                animation_mode=str(
                    cfg.DASHBOARD_CONFIG.get("animation_mode", "normal")
                ),
                time_zone_status=lambda: time_zone.running_zone(
                    time_zone.read_config(cfg.config_path()), paths.resolve_data_dir(base_dir=cfg.BASE_DIR)
                ),
                flow_links=cfg.DASHBOARD_CONFIG.get("flow_links"),
                device_links=cfg.device_links(
                    cfg.CONFIG.get("devices"),
                    cfg.CONFIG.get("grid_meter")
                ),
                remember_open_sections=cfg.safe_bool(
                    cfg.DASHBOARD_CONFIG.get("remember_open_sections", False),
                    False
                ),
                session_timeout_seconds=cfg.safe_session_timeout(
                    cfg.DASHBOARD_CONFIG.get(
                        "session_idle_timeout_seconds", 1800
                    ),
                    1800
                ),
                session_absolute_max_seconds=cfg.safe_session_timeout(
                    cfg.DASHBOARD_CONFIG.get(
                        "session_absolute_max_seconds", 43200
                    ),
                    43200
                ),
                runtime_validation=runtime_validation,
                schedule_api=ScheduleApi(
                    schedule_store,
                    runtime_state=runtime_state,
                    devices=lambda: schedule_devices,
                    validation_context=runtime_validation,
                    zone=schedule_zone,
                    clock=lambda: datetime.now(timezone.utc),
                    scheduler=scheduler,
                    device_settings=lambda: offered_by_device(devices),
                ),
                device_settings=lambda: offered_by_device(devices),
                built_devices=[dev.name for dev in devices],
                socket_path=resolve_dashboard_socket_path(resolve_data_dir(base_dir=base_dir)),
            )
        except Exception as e:
            log_event(
                logging.WARNING,
                "dashboard_start_failed",
                error=e
            )

    # Native InfluxDB telemetry writer: active only when influxdb is enabled and
    # we are reading real hardware (not simulation/replay). Started lazily and
    # non-blocking; InfluxDB being unavailable never blocks or stops the EMS.
    # Beside it, the schema keeper creates the analytics buckets and tasks the
    # writer's data flows into, and keeps asking until InfluxDB accepts them.
    influx_writer = None
    influx_schema_keeper = None
    forecast_service = None

    def forecast_settings():
        return cfg.forecast_over(cfg.FORECAST_CONFIG, runtime_state.snapshot())

    def forecast_on():
        return forecast_settings()["enabled"] is True
    if not cfg.SIMULATION_MODE and not getattr(args, "replay", None):
        try:
            from ems.history.schema_keeper import drop_replaced_confirmations

            drop_replaced_confirmations(cfg.INFLUXDB_CONFIG, cfg.SETTINGS_READ_AT)
        except Exception as e:
            log_event(logging.WARNING, "influx_schema_confirmed_retention_unsettled", error=e)
    if (
        cfg.INFLUXDB_CONFIG
        and cfg.INFLUXDB_CONFIG.get("enabled")
        and not cfg.SIMULATION_MODE
        and not getattr(args, "replay", None)
    ):
        try:
            from ems.history.influx_writer import InfluxTelemetryWriter

            influx_writer = InfluxTelemetryWriter(cfg.INFLUXDB_CONFIG, forecast_wanted=forecast_on)
            influx_writer.start()
        except Exception as e:
            log_event(logging.WARNING, "influx_writer_start_failed", error=e)
            influx_writer = None
        try:
            from ems.history.schema_keeper import start_schema_keeper

            influx_schema_keeper = start_schema_keeper(cfg.INFLUXDB_CONFIG, forecast_wanted=forecast_on)
        except Exception as e:
            log_event(logging.WARNING, "influx_schema_keeper_start_failed", error=e)

    if not cfg.SIMULATION_MODE and not getattr(args, "replay", None):
        try:
            from ems.forecast.publish import build_publisher
            from ems.forecast.service import ForecastService, waking, worker_starter
            from ems.forecast.worker import ForecastWorker, devices_from_config

            forecast_status_path = paths.resolve_forecast_status_path(cfg.runtime_state_path(), cfg.live_dir())
            forecast_devices = devices_from_config(cfg.CONFIG)

            start_forecast_worker = worker_starter(
                lambda settings: build_publisher(settings, cfg.CONFIG),
                lambda settings, publisher: ForecastWorker(
                    settings,
                    cfg.INFLUXDB_CONFIG,
                    forecast_devices,
                    schedule_zone,
                    forecast_status_path,
                    publisher=publisher,
                ),
            )

            wake_keeper = influx_schema_keeper.wake if influx_schema_keeper is not None else (lambda: None)
            forecast_service = ForecastService(forecast_settings, waking(start_forecast_worker, wake_keeper))
            forecast_service.start()
        except Exception as e:
            log_event(logging.WARNING, "forecast_start_failed", error=e)
            forecast_service = None

    # Zendure MQTT telemetry runtime. It reads snapshots and drives no writes;
    # any control device shares its broker service so a broker used by both keeps
    # a single connection and snapshot cache.
    zendure_mqtt_runtime = None
    zendure_mqtt_status_path = None

    def _mqtt_control_status():
        if zendure_mqtt_control_runtime is None:
            return None
        return zendure_mqtt_control_runtime.status()

    try:
        from ems.zendure_mqtt.runtime import build_zendure_mqtt_runtime

        shared_services = (
            zendure_mqtt_control_runtime.services_by_ref
            if zendure_mqtt_control_runtime is not None
            else None
        )
        zendure_mqtt_runtime = build_zendure_mqtt_runtime(
            cfg.CONFIG, shared_services=shared_services
        )
        zendure_mqtt_runtime.start()
        status = zendure_mqtt_runtime.status()
        log_event(
            logging.INFO,
            "zendure_mqtt_runtime",
            enabled=status["enabled"],
            broker_configured=status["broker_configured"],
            broker_count=status.get("broker_count", 0),
            running=status["running"],
            configured_devices=status["configured_device_count"],
            invalid_devices=status["invalid_device_count"],
        )
        # Persist a live status snapshot Admin can prefer over its config-derived
        # fallback. Read-only: no broker publish is involved. Control devices are
        # merged in so they appear in runtime status too.
        zendure_mqtt_status_path = os.path.join(cfg.live_dir(), paths.ZENDURE_MQTT_STATUS_FILENAME)
        zendure_mqtt_runtime.write_status_file(
            zendure_mqtt_status_path, control_status=_mqtt_control_status()
        )
    except Exception as e:
        log_event(logging.WARNING, "zendure_mqtt_runtime_start_failed", error=e)

    frost_recorder = build_frost_recorder(
        lambda: cfg.frost_placement(runtime_state),
        devices,
        enabled=not cfg.SIMULATION_MODE and not getattr(args, "replay", None),
    )
    ems = EMSController(
        devices,
        shelly,
        runtime_state=runtime_state,
        dashboard_store=dashboard_store,
        influx_writer=influx_writer,
        zendure_mqtt_runtime=zendure_mqtt_runtime,
        read_only_devices=read_only_devices,
        winter_store=None if cfg.SIMULATION_MODE else build_winter_store(),
        scheduler=scheduler,
        power_limits=runtime_validation,
        frost_recorder=frost_recorder,
    )
    pv_input_watch = None
    if not cfg.SIMULATION_MODE and not getattr(args, "replay", None):
        try:
            pv_input_watch = PvInputWatch(
                paths.resolve_pv_input_watch_path(cfg.runtime_state_path()),
                unused_for=lambda name: unused_pv_inputs(cfg.device_config_entry(name)),
                zone=schedule_zone,
            )
        except Exception as e:
            log_event(logging.WARNING, "pv_input_watch_failed", error=e)
    control_status = ControlStatusWriter(
        paths.resolve_control_status_path(cfg.runtime_state_path(), cfg.live_dir()),
        loaded_devices=cfg.LOADED_DEVICES,
        pv_input_watch=pv_input_watch,
        config_sha256=cfg.RUNNING_CONFIG_SHA256,
        time_zone={
            "zone": time_zone.zone_key(schedule_zone),
            "source": zone_source,
        },
    )

    stopped_by = install_stop_signal_handlers()

    log_event(logging.INFO, "ems_started")

    start_time = time.time()
    cycles = 0

    bounded = bool(args.once or args.max_cycles or args.duration)
    try:
        while True:
            if bounded:
                ems.run_once()
            else:
                ems.run_guarded()
            cycles += 1
            if pv_input_watch is not None:
                pv_input_watch.observe_controller(ems)
            control_status.write(ems)

            # Self-heal: re-attempt broker connections that failed at boot.
            # start() is idempotent, never raises on connection failure and
            # throttles failed attempts internally.
            if zendure_mqtt_control_runtime is not None:
                zendure_mqtt_control_runtime.start()
            if zendure_mqtt_runtime is not None:
                zendure_mqtt_runtime.start()

            if zendure_mqtt_runtime is not None and zendure_mqtt_status_path is not None:
                zendure_mqtt_runtime.write_status_file(
                    zendure_mqtt_status_path, control_status=_mqtt_control_status()
                )

            if args.once:
                log_event(
                    logging.INFO,
                    "ems_stopped",
                    reason="once",
                    cycles=cycles
                )
                break

            if args.max_cycles and cycles >= args.max_cycles:
                log_event(
                    logging.INFO,
                    "ems_stopped",
                    reason="max_cycles",
                    cycles=cycles
                )
                break

            if args.duration and time.time() - start_time >= args.duration:
                log_event(
                    logging.INFO,
                    "ems_stopped",
                    reason="duration",
                    cycles=cycles,
                    duration_s=round(time.time() - start_time, 1)
                )
                break
    finally:
        # Who ended the run decides what happens to a running AC charge.
        #
        # A stop someone asked for is usually a restart -- an update, a config
        # change, a host reboot -- and the operator's instruction is that the
        # last state survives it. Discharging devices already do: nothing resets
        # their outputLimit, here or anywhere. Charging is the only device power
        # state this block ever touched, so honouring that means leaving it
        # alone. The export a full device was allowed is refused on every stop:
        # a charge ends at its SoC ceiling, an allowed export never does.
        #
        # A stop the EMS reached by itself is different: --once, --max-cycles,
        # --duration, or an unhandled error. Nothing is coming back to supervise
        # the charge, so the device is returned.
        #
        # The window is bounded either way -- the charge ends at the device's
        # own SoC ceiling -- but an update that never completes leaves it
        # drawing until then. See docs/user/safety.md.
        if stopped_by["signal"]:
            # Name the devices, or the line says a restart is coming without
            # saying what is still drawing while it does. Silent when nothing
            # was charging, which is the normal case.
            charging = ems.charges_held_by_ems()
            if charging:
                log_event(
                    logging.INFO,
                    "ac_charge_kept_across_stop",
                    signal=stopped_by["signal"],
                    reason="operator_stop_preserves_device_state",
                    devices=",".join(sorted(charging)),
                    charging_w=sum(charging.values()),
                )
        else:
            ems.release_charging_devices()
        ems.restore_grid_export()
        # Release the grid-meter client's runtime resources (the MQTT grid meter
        # owns a network loop/connection/thread; HTTP clients own none). Safe and
        # idempotent, and never masks a primary shutdown error.
        close_grid_meter_client(shelly)
        if read_only_devices is not None:
            read_only_devices.close()
        for paced_battery in paced_batteries:
            paced_battery.close()
        e3dc_sessions.close()
        sunspec_links.close()
        if influx_writer:
            influx_writer.stop()
        if influx_schema_keeper is not None:
            influx_schema_keeper.stop()
        if forecast_service is not None:
            forecast_service.stop()
        if zendure_mqtt_runtime is not None:
            zendure_mqtt_runtime.stop()
        if zendure_mqtt_control_runtime is not None:
            zendure_mqtt_control_runtime.stop()


if __name__ == "__main__":
    main()

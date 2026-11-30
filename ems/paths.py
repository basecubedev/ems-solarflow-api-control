# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Central path resolution shared by EMS core and its management tools.

This module is intentionally tiny and import-side-effect-free so that both
``emsctl.py`` and ``ems.diagnostics`` can depend on it without creating an
import cycle (``ems.diagnostics`` must never import ``emsctl``).
"""

import contextlib
import os
import shutil
import tempfile
from pathlib import Path

# Project root = the directory that contains this ``ems/`` package.
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCKER_TEMPLATE_PATH = Path("/app/config.template.json")

# Config layout states describe how the standard (``config/config.json``) and
# legacy (``config.json``) locations coexist in an install root.
LAYOUT_NONE = "none"
LAYOUT_LEGACY_ROOT_ONLY = "legacy_root_only"
LAYOUT_STANDARD_ONLY = "standard_only"
LAYOUT_BOTH_SAME = "both_same"
LAYOUT_BOTH_DIFFERENT = "both_different"


def _base_path(base_dir=None):
    return Path(BASE_DIR if base_dir is None else base_dir)


def resolve_config_path(explicit_path=None, *, base_dir=None):
    """Resolve the active EMS config or its canonical creation target."""

    if explicit_path:
        return Path(explicit_path)

    env_path = os.environ.get("EMS_CONFIG_FILE")
    if env_path:
        return Path(env_path)

    return _base_path(base_dir) / "config" / "config.json"


ROOT_CONFIG_MOVED_SUFFIX = ".moved-to-config"


def root_config_waiting(base_dir=None):
    """The ``config.json`` at the install root the next EMS start moves into ``config/``, or None.

    Only the EMS's start moves it (``move_root_config_into_config_dir``): it
    alone knows whether it was told a config file to read, so emsctl and
    diagnose read the waiting file where it is and name it instead of moving it.
    """

    base = _base_path(base_dir)
    legacy = base / "config.json"
    canonical = base / "config" / "config.json"
    if legacy.is_file() and not canonical.exists() and not canonical.is_symlink():
        return legacy
    return None


def move_root_config_into_config_dir(base_dir=None):
    """Move a ``config.json`` kept at the install root into ``config/``, once.

    Native installs set up before 2026-07-05 kept their config at the root;
    v0.11.0 reads only ``config/config.json``. The root file is copied into
    place under a staged name of its own and moved over it, and then renamed
    ``config.json.moved-to-config``, so a stop in between leaves a readable
    config. A root ``config.json`` that is a symbolic link becomes a link to the
    same file. A ``config/config.json`` already there is the one releases before
    v0.11.0 read too, so the root file stays as it is. Returns the new path, or
    ``None`` when nothing moved; an ``OSError`` is the caller's to report.
    """

    base = _base_path(base_dir)
    legacy = base / "config.json"
    canonical = base / "config" / "config.json"
    if not legacy.is_file() or canonical.exists() or canonical.is_symlink():
        return None
    canonical.parent.mkdir(parents=True, exist_ok=True)
    fd, staged = tempfile.mkstemp(prefix=".config.json.", suffix=".moving", dir=canonical.parent)
    os.close(fd)
    try:
        if legacy.is_symlink():
            os.unlink(staged)
            os.symlink(os.path.realpath(legacy), staged)
        else:
            shutil.copy2(legacy, staged)
        os.replace(staged, canonical)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(staged)
        raise
    with contextlib.suppress(FileNotFoundError):
        os.replace(legacy, legacy.with_name(legacy.name + ROOT_CONFIG_MOVED_SUFFIX))
    return canonical


def standard_config_path(base_dir=None):
    """The canonical Docker/Admin config location, regardless of existence."""

    return _base_path(base_dir) / "config" / "config.json"


def legacy_config_path(base_dir=None):
    """The legacy native root config location, regardless of existence."""

    return _base_path(base_dir) / "config.json"


def detect_config_layout_state(base_dir=None):
    """Classify how the standard and legacy config locations coexist.

    Returns one of ``LAYOUT_NONE``, ``LAYOUT_LEGACY_ROOT_ONLY``,
    ``LAYOUT_STANDARD_ONLY``, ``LAYOUT_BOTH_SAME`` or ``LAYOUT_BOTH_DIFFERENT``.
    ``both_*`` compares file contents so callers can tell an in-progress
    migration (identical) from two diverged configs.
    """

    standard = standard_config_path(base_dir)
    legacy = legacy_config_path(base_dir)
    standard_exists = standard.exists()
    legacy_exists = legacy.exists()

    if not standard_exists and not legacy_exists:
        return LAYOUT_NONE
    if standard_exists and not legacy_exists:
        return LAYOUT_STANDARD_ONLY
    if legacy_exists and not standard_exists:
        return LAYOUT_LEGACY_ROOT_ONLY

    try:
        same = standard.read_bytes() == legacy.read_bytes()
    except OSError:
        same = False
    return LAYOUT_BOTH_SAME if same else LAYOUT_BOTH_DIFFERENT


def install_root_for_config(config_path):
    """The install root a config file belongs to.

    The parent of ``config/`` for the canonical layout, the file's own
    directory for the legacy root ``config.json``.
    """

    parent = Path(config_path).parent
    return parent.parent if parent.name == "config" else parent


def resolve_template_path(explicit_path=None, *, base_dir=None):
    """Resolve the EMS template, including the Docker image fallback."""

    if explicit_path:
        return Path(explicit_path)

    env_path = os.environ.get("EMS_TEMPLATE_FILE")
    if env_path:
        return Path(env_path)

    base = _base_path(base_dir)
    canonical = base / "config" / "config.template.json"
    legacy = base / "config.template.json"
    if canonical.exists():
        return canonical
    if legacy.exists():
        return legacy
    if DOCKER_TEMPLATE_PATH.exists():
        return DOCKER_TEMPLATE_PATH
    return canonical


def resolve_data_dir(explicit_path=None, *, base_dir=None):
    """Resolve the EMS mutable-data directory."""

    return Path(explicit_path) if explicit_path else _base_path(base_dir) / "data"


DASHBOARD_SOCKET_FILENAME = "dashboard.sock"


UNIX_SOCKET_PATH_MAX_BYTES = 107


def dashboard_socket_path_fits(path):
    """Whether ``path`` fits a Unix socket address: at most ``UNIX_SOCKET_PATH_MAX_BYTES`` bytes.

    A longer one cannot be bound or connected to, so the Admin console, which
    sees the install directory at its host path, has no way to an EMS
    installed that deep.
    """

    return len(os.fsencode(str(path))) <= UNIX_SOCKET_PATH_MAX_BYTES


def resolve_dashboard_socket_path(data_dir):
    """The local socket the EMS's dashboard server answers on besides its port.

    It lies in the data directory, which the Admin console mounts at the same
    place it holds the rest of the installation, so the console reaches the EMS
    through the file and needs no port of the host's.
    """

    return Path(data_dir) / "run" / DASHBOARD_SOCKET_FILENAME


ZENDURE_MQTT_STATUS_FILENAME = "zendure-mqtt-status.json"


def resolve_zendure_mqtt_status_path(explicit_path=None, *, base_dir=None):
    """Resolve the live Zendure MQTT telemetry status file.

    The running EMS persists a credential-free status snapshot here so out-of-
    process readers (Admin) can prefer live runtime state over a config-derived
    fallback without talking to the broker themselves.
    """

    if explicit_path:
        return Path(explicit_path)
    return resolve_data_dir(base_dir=base_dir) / ZENDURE_MQTT_STATUS_FILENAME


CONTROL_STATUS_FILENAME = "control-status.json"


def resolve_control_status_path(runtime_state_path):
    """Resolve the live control snapshot beside the runtime-state file.

    The EMS and every diagnose caller already agree on the runtime-state path,
    so the snapshot of one installation is found from it, ``--runtime-state``
    overrides included.
    """

    return Path(runtime_state_path).with_name(CONTROL_STATUS_FILENAME)


PV_INPUT_WATCH_FILENAME = "pv-input-watch.json"


def resolve_pv_input_watch_path(runtime_state_path):
    """Resolve the PV input watch (ems/pv_input_watch.py) beside the runtime-state file."""

    return Path(runtime_state_path).with_name(PV_INPUT_WATCH_FILENAME)


SCHEDULES_FILENAME = "schedules.json"


def resolve_schedules_path(runtime_state_path):
    """Resolve the schedule rules beside the runtime-state file, as the EMS,
    emsctl and the dashboard all find the runtime state from one path."""

    return Path(runtime_state_path).with_name(SCHEDULES_FILENAME)


def resolve_compose_path(explicit_path=None, *, base_dir=None):
    """Resolve the EMS Compose file."""

    return (
        Path(explicit_path)
        if explicit_path
        else _base_path(base_dir) / "docker-compose.yml"
    )


def resolve_project_path(path):
    if not path:
        return path
    if os.path.isabs(path):
        return path
    return os.path.join(BASE_DIR, path)


RUNTIME_STATE_PATH_WITHOUT_SETTING = "data/runtime-state.json"
RUNTIME_STATE_PATH_BEFORE_V0_11 = "runtime-state.json"
RUNTIME_STATE_LAST_GOOD_SUFFIX = ".last-good"
MOVED_TO_DATA_SUFFIX = ".moved-to-data"


def moved_into_data(path):
    """Whether a start of v0.11.0 or later moved the file at ``path`` into the ``data/`` folder beside it.

    The file is gone, its old copy kept as ``<path>.moved-to-data``, and
    ``data/`` holds it: a writer that found the path before the move must not
    write it back there.
    """

    path = os.fspath(path)
    return (
        not os.path.exists(path)
        and os.path.exists(path + MOVED_TO_DATA_SUFFIX)
        and os.path.exists(os.path.join(os.path.dirname(path), "data", os.path.basename(path)))
    )


def runtime_state_setting(system, root):
    """The runtime-state path a config's ``system`` section runs, as written or relative to ``root``.

    Its own ``runtime_state_path``; without one ``data/runtime-state.json``,
    as the template names it. A release before v0.11.0 kept the runtime state
    of a config without the setting beside the installation, as
    ``runtime-state.json``: until a live start has moved it into ``data/``
    (``ems.runtime_state.move_runtime_state_into_data``), every reader takes
    that file, or its last good copy where only that is left, so no writer
    starts a second one.
    """

    named = system.get("runtime_state_path") if isinstance(system, dict) else None
    if named:
        return named
    root = str(root)
    earlier = os.path.join(root, RUNTIME_STATE_PATH_BEFORE_V0_11)
    if not os.path.exists(os.path.join(root, RUNTIME_STATE_PATH_WITHOUT_SETTING)) and (
        os.path.exists(earlier) or os.path.exists(earlier + RUNTIME_STATE_LAST_GOOD_SUFFIX)
    ):
        return RUNTIME_STATE_PATH_BEFORE_V0_11
    return RUNTIME_STATE_PATH_WITHOUT_SETTING


def resolve_runtime_path(args, config):
    if args.runtime_state:
        path = args.runtime_state
    else:
        system = config.get("system") if isinstance(config, dict) else None
        path = runtime_state_setting(system, BASE_DIR)

    if not os.path.isabs(path):
        path = os.path.join(BASE_DIR, path)

    return path


def resolve_dashboard_auth_path(args, config):
    # Lazy import keeps this module dependency-light; dashboard.auth only pulls
    # in stdlib, so the cost is negligible when it is needed.
    from dashboard import auth as dashboard_auth

    path = getattr(args, "dashboard_auth", None) or (
        config.get("dashboard", {})
        .get("auth_file", dashboard_auth.DEFAULT_AUTH_FILE)
    )

    if not os.path.isabs(path):
        path = os.path.join(BASE_DIR, path)

    return path

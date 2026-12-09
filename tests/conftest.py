# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared pytest fixtures for the EMS test suite."""

import os
import shutil
import tempfile
from pathlib import Path

import pytest

from ems import paths
from tests import checkout_data_guard
from tests.scratch_guard import scratch_shortfall
from tests.shards import load_weights, parse_shard, select

# Focused Zendure MQTT development-release gate: the fast, hardware-free subset
# that must pass on every feature/development build without running the full
# non-Docker regression. Grouped by the release-contract categories. The real
# Mosquitto lifecycle tests are a separate Docker tier (marked ``docker``) and
# are intentionally NOT listed here so this gate stays fast and deterministic.
# Run it with: pytest -m mqtt_release
#
# This name-based allowlist is the one remaining compatibility bridge: every
# other classification lives in a module-level ``pytestmark``. It is kept
# because the gate is a curated subset rather than a functional area, and
# ``tests/test_test_classification.py`` fails when it names a module that no
# longer exists. Classify anything new with markers instead.
MQTT_RELEASE_MODULES = frozenset(
    {
        # MQTT command lifecycle
        "test_zendure_mqtt_command_lifecycle",
        "test_zendure_mqtt_command_coordinator",
        "test_zendure_mqtt_command_state",
        "test_zendure_mqtt_confirmation",
        "test_zendure_mqtt_no_ack_confirmation",
        "test_zendure_mqtt_safety_preemption",
        "test_zendure_mqtt_reply_contract",
        "test_controller_write_dispatch",
        "test_zendure_mqtt_dispatch_audit",
        # MQTT profile and capability selection
        "test_zendure_hardware_profiles",
        "test_zendure_hardware_resolution",
        "test_zendure_hardware_evidence",
        "test_zendure_power_capability",
        "test_zendure_mqtt_power_write_profile",
        "test_zendure_mqtt_power_adapter",
        "test_zendure_mqtt_target_validation",
        "test_zendure_mqtt_evidence_provenance",
        # Admin MQTT config round trips
        "test_ems_zendure_mqtt_config_mapping",
        "test_admin_maintenance_explicit_identifier_clear",
        "test_admin_mqtt_control_use_case",
        "test_admin_mqtt_setup_maintenance_parity",
        # Admin migration review and apply
        "test_zendure_mqtt_migration",
        "test_zendure_mqtt_migration_integration",
        "test_zendure_mqtt_migration_validation",
        "test_admin_zendure_mqtt_migration_apply",
        "test_admin_zendure_mqtt_migration_endpoints",
        # Admin packaged-image imports
        "test_admin_docker_image_contract",
    }
)


def pytest_collection_modifyitems(config, items):
    """Auto-apply the ``mqtt_release`` marker to the focused release modules.

    Centralized here so the focused gate is defined in one place instead of
    editing a ``pytestmark`` in every module; a module rename surfaces as a
    missing member in :data:`MQTT_RELEASE_MODULES` via the guard test.
    """

    marker = pytest.mark.mqtt_release
    for item in items:
        module = getattr(item, "module", None)
        name = getattr(module, "__name__", "").rsplit(".", 1)[-1]
        if name in MQTT_RELEASE_MODULES:
            item.add_marker(marker)


def pytest_addoption(parser):
    parser.addoption(
        "--shard",
        default=None,
        help="K/N: run only the test files of shard K of N, balanced by tests/shard_weights.json",
    )


@pytest.hookimpl(tryfirst=True)
def pytest_collection_finish(session):
    """Keep this runner's shard, then refuse a run that cannot fit its own scratch data.

    This is the last hook before anything is written and the first one that
    sees the *final* selection: marker deselection happens inside
    ``pytest_collection_modifyitems``, so sharding or counting there would
    split or refuse a targeted tier by the suite it was filtered out of.
    """

    try:
        shard = parse_shard(session.config.getoption("--shard"))
    except ValueError as exc:
        raise pytest.UsageError(str(exc)) from None
    if shard is not None:
        kept, left = select(session.items, shard, load_weights())
        if left:
            session.config.hook.pytest_deselected(items=left)
        session.items[:] = kept

    temp_dir = tempfile.gettempdir()
    shortfall = scratch_shortfall(
        shutil.disk_usage(temp_dir).free,
        len(session.items),
        temp_dir,
        retention_policy=session.config.getini("tmp_path_retention_policy"),
    )
    if shortfall:
        raise pytest.UsageError(shortfall)


REPOSITORY_SECRETS_DIR = Path(__file__).resolve().parents[1] / "config" / "secrets"


def _inside_repository_secrets(directory):
    resolved = Path(os.path.realpath(directory))
    return resolved == REPOSITORY_SECRETS_DIR or REPOSITORY_SECRETS_DIR in resolved.parents


@pytest.fixture(autouse=True)
def _the_control_tuning_a_test_runs_is_put_back():
    """A controller takes the control tuning its runtime state holds when it is built
    (``EMSController.run_live_control_tuning``); the next test starts from the one before."""

    import copy

    from ems import config as cfg

    tuning = copy.deepcopy(cfg.installed_control_tuning())
    yield
    cfg.install_control_tuning(tuning)


@pytest.fixture(autouse=True)
def _the_frost_recorder_ram_stays_in_the_test(monkeypatch, tmp_path_factory):
    """Put the frost recorder's RAM root (``ems.frost_recorder.RAM_ROOT``, ``/dev/shm``) in a scratch directory.

    The recorder runs in RAM by default, so a test that builds one from the
    defaults would otherwise leave a directory in the host's ``/dev/shm``. A
    test may still point the root at a directory of its own.
    """

    from ems import frost_recorder

    root = tmp_path_factory.mktemp("shm")
    monkeypatch.setattr(frost_recorder, "RAM_ROOT", str(root))


@pytest.fixture(autouse=True)
def _repository_secrets_stay_untouched(monkeypatch):
    """Refuse any credential-store write into the checkout's ``config/secrets``.

    A server or store built without an isolated install root resolves its
    secrets directory to the repository's own ``config/secrets``; a test that
    saved a credential there once left a real ``mqtt-home.json`` behind. The
    write primitives fail the test instead, so a missing isolation is a red
    test rather than a stray file.
    """

    from admin import credential_store

    files = credential_store._EncryptedFiles

    def guarded(name):
        original = getattr(files, name)

        def refuse_repository_write(self, *args, **kwargs):
            if _inside_repository_secrets(self.secrets_dir):
                raise AssertionError(
                    f"test wrote into the repository's {REPOSITORY_SECRETS_DIR}; "
                    "use isolated_install_root or pass a tmp_path credential store"
                )
            return original(self, *args, **kwargs)

        monkeypatch.setattr(files, name, refuse_repository_write)

    for name in ("_atomic_write", "delete_file", "_load_or_create_key"):
        guarded(name)


REPOSITORY_RETENTION_RECORD = (
    Path(__file__).resolve().parents[1] / "data" / "influx-retention-confirmed.json"
)


@pytest.fixture(autouse=True)
def _repository_retention_record_stays_untouched(monkeypatch):
    """Refuse any write to the checkout's own ``data/influx-retention-confirmed.json``.

    An EMS started in a test without an isolated install root removes the
    confirmed retentions its settings do not ask for; in a developer checkout
    those are the ones a local Admin recorded. The write fails instead, which
    the start logs and goes on from.
    """

    from ems.history import confirmed_retention

    original = confirmed_retention._write

    def refuse_repository_write(path, entries):
        if Path(path).resolve() == REPOSITORY_RETENTION_RECORD:
            raise AssertionError(
                f"test wrote the repository's {REPOSITORY_RETENTION_RECORD}; use isolated_install_root"
            )
        return original(path, entries)

    monkeypatch.setattr(confirmed_retention, "_write", refuse_repository_write)


REPOSITORY_BACKFILL_RECORD = Path(__file__).resolve().parents[1] / "data" / "influx-backfill.json"


@pytest.fixture(autouse=True)
def _repository_backfill_record_stays_untouched(monkeypatch):
    """Refuse any write to the checkout's own ``data/influx-backfill.json``.

    An EMS started in a test whose keeper reaches an InfluxDB would record
    there what it recomputed; the write fails instead, which the keeper logs
    and goes on from.
    """

    from ems.history import backfill

    original = backfill._save

    def refuse_repository_write(path, record):
        if Path(path).resolve() == REPOSITORY_BACKFILL_RECORD:
            raise AssertionError(f"test wrote the repository's {REPOSITORY_BACKFILL_RECORD}; use tmp_path")
        return original(path, record)

    monkeypatch.setattr(backfill, "_save", refuse_repository_write)


REPOSITORY_DATA_DIR = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture(autouse=True)
def _backup_plaintext_stays_out_of_the_checkout(request, tmp_path_factory, monkeypatch):
    """Stage a password-protected archive's plaintext in a temporary folder, not in the checkout's ``data/``.

    ``ems.backup.plaintext_dir`` resolves the installation's data folder; a
    backup test without an isolated install root would decrypt into, and
    sweep, the developer's own ``data/``. A test that names its install root
    through ``EMS_INSTALL_DIR`` keeps it. Only the ``backup_restore`` tests,
    so a test of what a module imports never sees ``ems.backup`` loaded.
    """

    if request.node.get_closest_marker("backup_restore") is None:
        return
    from ems import backup

    original = backup.plaintext_dir

    def outside_the_checkout():
        found = original()
        if Path(found).resolve() == REPOSITORY_DATA_DIR:
            folder = tmp_path_factory.mktemp("plaintext")
            return str(folder)
        return found

    monkeypatch.setattr(backup, "plaintext_dir", outside_the_checkout)


def pytest_configure(config):
    checkout_data_guard.install()


@pytest.fixture(scope="session", autouse=True)
def _checkout_data_untouched_to_the_end():
    """Fail the last test of a process when a write into the checkout's ``data/`` came after it.

    A module or session fixture's teardown and a thread still running write
    after every test's own check; without this check such a write would go
    unreported.
    """

    yield
    _refuse_checkout_data_writes("after the last test of this process (a fixture's teardown or a thread)")


@pytest.fixture(autouse=True)
def _checkout_data_stays_untouched():
    """Fail a test that wrote into the checkout's own ``data/`` (``tests/checkout_data_guard.py``).

    The write itself was refused already; this fails the test even where the
    code under test caught that refusal. A write found before the test began
    came from a fixture's setup or teardown, or from a thread an earlier test
    left running.
    """

    _refuse_checkout_data_writes("before this test began")
    yield
    _refuse_checkout_data_writes("during this test")


def _refuse_checkout_data_writes(when):
    writes = checkout_data_guard.take()
    if writes:
        listed = "\n".join(f"  {event} {path}" for event, path in writes)
        raise checkout_data_guard.CheckoutDataWrite(
            f"writes into the checkout's data/ {when}:\n{listed}\n"
            "use tmp_path, EMS_ADMIN_DATA_DIR, EMS_INSTALL_DIR or isolated_install_root"
        )


@pytest.fixture
def isolated_install_root(tmp_path_factory, monkeypatch):
    """Point EMS path resolution at an empty temporary install root.

    Admin config preview/export/server code resolves the active EMS config
    through ``ems.paths`` (``paths.BASE_DIR`` when no explicit install root is
    given). In a real developer checkout that root holds a gitignored
    ``config/config.json`` and ``data/`` left behind by running EMS locally, so
    the default resolution would read the developer's real runtime files and let
    the outcome depend on the working tree.

    Isolating ``BASE_DIR`` to an empty directory (and clearing any ambient EMS
    path env overrides) keeps those tests deterministic without requiring a
    clean checkout or ``git clean -fdX``. Tests that intentionally validate path
    resolution override ``BASE_DIR``/``EMS_INSTALL_DIR`` themselves, which layers
    cleanly on top of this baseline.
    """

    root = tmp_path_factory.mktemp("isolated_install_root")
    for var in ("EMS_INSTALL_DIR", "EMS_CONFIG_FILE", "EMS_TEMPLATE_FILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(paths, "BASE_DIR", str(root))
    monkeypatch.setenv("EMS_ADMIN_DATA_DIR", str(root / "admin-data"))
    return root


@pytest.fixture
def rename_fault(monkeypatch):
    """Fault the real atomic rename for one exact destination path.

    Everything a production atomic writer does up to ``os.replace`` still runs —
    its own lock, record validation, temp file, ``fsync`` — so the write fails
    the way a full or read-only disk fails it: a raw ``OSError`` out of the
    store, not an already-normalized store error.
    """

    faults = {}
    real_replace = os.replace

    def replace(source, destination, *args, **kwargs):
        error = faults.get(str(Path(destination)))
        if error is not None:
            raise error
        return real_replace(source, destination, *args, **kwargs)

    monkeypatch.setattr(os, "replace", replace)

    def arm(path, error=None):
        key = str(Path(path))
        if error is None:
            faults.pop(key, None)
        else:
            faults[key] = error

    return arm


@pytest.fixture
def read_fault(monkeypatch):
    """Fault a production record read for one exact path."""

    faults = {}
    real_read = Path.read_bytes

    def read_bytes(self):
        error = faults.get(str(self))
        if error is not None:
            raise error
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)

    def arm(path, error=None):
        key = str(Path(path))
        if error is None:
            faults.pop(key, None)
        else:
            faults[key] = error

    return arm


@pytest.fixture
def production_chroot_chain(monkeypatch, tmp_path):
    """Report the temporary export chain as the root-owned one it stands for.

    ``sshd`` refuses a ``ChrootDirectory`` whose path components are not
    root-owned or are group- or world-writable, and the appliance enforces the
    same rule — but only for a real root process. A temporary tree can never
    satisfy it: everything above ``tmp_path`` belongs to whoever runs the tests,
    which made these tests pass as a normal user and fail as root for a reason
    that had nothing to do with what they assert.

    The observation is replaced, not the rule: the chain is described the way a
    production ``/srv/ems-appliance-export`` looks, so the surrounding
    assertions hold in both contexts. The rule itself is covered against
    injected observations in ``tests/test_appliance_chroot_chain_policy.py``,
    and against a real root filesystem by the Docker export tier.
    """

    import os as os_module
    import stat as stat_module

    from appliance import export_state, paths as appliance_paths

    def observed(component):
        entry = os_module.stat(component)
        fields = list(entry)
        fields[0] = stat_module.S_IFMT(entry.st_mode) | 0o755
        fields[4] = 0
        fields[5] = 0
        return os_module.stat_result(tuple(fields))

    monkeypatch.setattr(
        export_state,
        "chroot_chain_problems",
        lambda export_root: appliance_paths.chroot_chain_problems(
            export_root, stat_fn=observed, euid=0
        ),
    )
    return tmp_path

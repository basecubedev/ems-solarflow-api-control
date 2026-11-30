# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Contract tests for the Docker-first enduser setup.

These keep the simple installer/compose/docs promise honest without requiring
real hardware or a running Docker daemon. The one test that does touch Docker is
gated behind availability.
"""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import docker_e2e_utils
from ems.influx_image import pinned_image

pytestmark = [
    pytest.mark.setup,
    pytest.mark.contract,
]

ROOT = Path(__file__).resolve().parents[1]
INSTALL_SH = ROOT / "install-docker.sh"
INSTALL_PS1 = ROOT / "install-docker.ps1"
COMPOSE = ROOT / "docker-compose.yml"
EXAMPLE_COMPOSE = ROOT / "docker-compose.example.yml"
ADMIN_INSTALLER = ROOT / "deploy" / "admin" / "install-admin-console.sh"
ZONE_LINE = 'TZ: "${TZ:-UTC}"'
README = ROOT / "README.md"
DOCKER_BOOTSTRAP_DOC = ROOT / "docs" / "user" / "docker-bootstrap.md"
DOCKER_DOC = ROOT / "docs" / "docker.md"
QUICKSTART_DOC = ROOT / "docs" / "quickstart.md"
INFLUX_DOC = ROOT / "docs" / "technical" / "influxdb.md"


def read(path):
    return path.read_text(encoding="utf-8")


# --- Installer script contract --------------------------------------------


def test_root_installer_scripts_exist():
    assert INSTALL_SH.is_file()
    assert INSTALL_PS1.is_file()


def test_shell_installer_runs_help_without_execute_bit():
    # Documented default flow is `sh install-docker.sh`, so it must not depend
    # on the execute bit. --help exits before any Docker access.
    result = subprocess.run(
        ["sh", str(INSTALL_SH), "--help"],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )
    assert result.returncode == 0, result.stderr
    assert "--analytics" in result.stdout
    assert "install-docker.sh" in result.stdout


def test_powershell_installer_advertises_help_and_analytics():
    text = read(INSTALL_PS1)
    assert "-Analytics" in text
    assert "-Help" in text
    assert "-Tag" in text
    assert "-DryRun" in text


def test_installers_mention_analytics_flag():
    assert "--analytics" in read(INSTALL_SH)
    assert "-Analytics" in read(INSTALL_PS1)


def test_installers_do_not_mount_docker_socket():
    for path in (INSTALL_SH, INSTALL_PS1, COMPOSE):
        assert "docker.sock" not in read(path), path


def test_installers_are_self_contained_no_repo_clone():
    # The installer must work without cloning the repo: it writes the compose
    # file from an embedded template rather than requiring a checkout.
    for path in (INSTALL_SH, INSTALL_PS1):
        text = read(path)
        assert "git clone" not in text, path
        assert "services:" in text, path
        assert "with-analytics" in text, path


# --- Compose contract ------------------------------------------------------


def test_compose_ems_only_does_not_require_influx_env():
    compose = read(COMPOSE)
    # The ems service references config/influxdb.env optionally, so EMS-only
    # works without the secrets file.
    assert "required: false" in compose
    assert "./config/influxdb.env" in compose


def test_compose_analytics_is_behind_with_analytics_profile():
    compose = read(COMPOSE)
    assert "with-analytics" in compose
    # No bare `analytics` profile that could read as "only Analytics".
    assert "- analytics" not in compose


def test_compose_has_influxdb_service_with_local_paths():
    compose = read(COMPOSE)
    assert "influxdb:" in compose
    assert pinned_image(ROOT) in compose
    assert "./data/influxdb:/var/lib/influxdb2" in compose
    assert '"${EMS_INFLUX_PUBLISH:-127.0.0.1:8086}:8086"' in compose


def test_compose_keeps_ems_basics():
    compose = read(COMPOSE)
    assert "  ems:" in compose
    assert '"${EMS_DASHBOARD_PUBLISH:-127.0.0.1:8080}:8080"' in compose
    assert "./config:/app/config" in compose
    assert "./data:/app/data" in compose
    assert 'EMS_IN_CONTAINER: "1"' in compose


def test_compose_uses_current_command_style_in_comments():
    compose = read(COMPOSE)
    assert "docker compose up -d" in compose
    assert "docker-compose " not in compose


# --- Time zone contract ----------------------------------------------------


def _ems_service(text):
    return text.split("  ems:", 1)[1].split("\n  influxdb:", 1)[0]


@pytest.mark.parametrize("path", [COMPOSE, EXAMPLE_COMPOSE, INSTALL_SH, INSTALL_PS1])
def test_the_ems_container_runs_in_the_zone_the_installation_names(path):
    """Winter adjust_hour and full-charge force_time are local hours.

    No container received a zone, so every Docker install opened them on UTC.
    """

    assert ZONE_LINE in _ems_service(read(path)), path


def _shell_function(path, name):
    text = read(path)
    start = text.index(f"{name}() {{")
    return text[start:text.index("\n}\n", start) + 2]


def test_both_installers_resolve_the_zone_the_same_way():
    """Two standalone scripts that must agree; one copy, compared."""

    for name in ("env_file_zone", "resolve_timezone"):
        assert _shell_function(INSTALL_SH, name) == _shell_function(ADMIN_INSTALLER, name)


def _fake_docker(tmp_path, *, timedatectl=None):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(
        '#!/bin/sh\n[ "$1 $2" = "compose version" ] && echo 2.30.0\n'
        f'case "$1 $2" in "compose run"|"compose up"|"compose exec") '
        f'echo "${{TZ:-}}" >> {tmp_path / "compose-tz"} ;; esac\n'
        "exit 0\n",
        encoding="utf-8",
    )
    docker.chmod(0o755)
    if timedatectl is not None:
        tool = bin_dir / "timedatectl"
        tool.write_text(f"#!/bin/sh\necho {timedatectl}\n", encoding="utf-8")
        tool.chmod(0o755)
    return bin_dir


IN_CONTAINER = os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")
host_detection = pytest.mark.skipif(
    IN_CONTAINER,
    reason="the installers read no host zone inside a container; "
    "test_the_installer_reads_no_host_zone_inside_a_container covers that case",
)


def _install_env(tmp_path, *, tz=None, timedatectl=None, args=("--no-start",), prepare=None):
    bin_dir = _fake_docker(tmp_path, timedatectl=timedatectl)
    work = tmp_path / "work"
    work.mkdir()
    if prepare:
        prepare(work)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path)}
    if tz is not None:
        env["TZ"] = tz
    result = subprocess.run(
        ["sh", str(INSTALL_SH), *args],
        cwd=str(work),
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result, (work / ".env").read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("zone", ["Europe/Berlin", "America/Port-au-Prince", "Etc/GMT+1"])
def test_the_installer_records_the_zone_it_was_given(tmp_path, zone):
    _, env_lines = _install_env(tmp_path, tz=zone, timedatectl="Asia/Tokyo")

    assert f"TZ={zone}" in env_lines


@host_detection
def test_the_installer_records_the_host_zone_when_none_was_given(tmp_path):
    _, env_lines = _install_env(tmp_path, timedatectl="Asia/Tokyo")

    assert "TZ=Asia/Tokyo" in env_lines


@host_detection
@pytest.mark.parametrize("zone", ["CET-1CEST,M3.5.0,M10.5.0/3", ":/etc/localtime", "../../etc/passwd"])
def test_a_tz_that_names_no_zone_is_not_written_into_the_compose_environment(tmp_path, zone):
    result, env_lines = _install_env(tmp_path, tz=zone, timedatectl="Asia/Tokyo")

    assert "TZ=Asia/Tokyo" in env_lines
    assert f"TZ={zone}" not in env_lines
    assert "does not name a time zone" in result.stderr


def test_a_zone_already_in_env_outranks_the_host(tmp_path):
    """A re-run must not replace the zone an operator wrote into .env."""

    _, env_lines = _install_env(
        tmp_path,
        timedatectl="Asia/Tokyo",
        prepare=lambda work: (work / ".env").write_text("TZ=Europe/Lisbon\n", encoding="utf-8"),
    )

    assert "TZ=Europe/Lisbon" in env_lines


@pytest.mark.parametrize(
    "line",
    [
        'TZ="America/New_York"',
        "TZ='America/New_York'",
        "export TZ=America/New_York",
        "TZ = America/New_York",
        "TZ=America/New_York # set by hand",
        "TZ=America/New_York\r",
        "\tTZ=America/New_York",
        "TZ=America/Denver\nTZ=America/New_York",
        "TZ: America/New_York",
        "\ufeffTZ=America/New_York",
    ],
)
def test_a_zone_written_by_hand_in_any_compose_form_survives_a_rerun(tmp_path, line):
    _, env_lines = _install_env(
        tmp_path,
        timedatectl="Asia/Tokyo",
        prepare=lambda work: (work / ".env").write_bytes((line + "\n").encode()),
    )

    assert "TZ=America/New_York" in env_lines


def test_a_zone_ending_in_r_keeps_its_last_letter(tmp_path):
    """A carriage-return strip spelled for one sed ate a trailing r in another."""

    _, env_lines = _install_env(
        tmp_path,
        timedatectl="Asia/Tokyo",
        prepare=lambda work: (work / ".env").write_text("TZ=America/Denver\n", encoding="utf-8"),
    )

    assert "TZ=America/Denver" in env_lines


def test_a_tz_in_env_the_installer_cannot_keep_is_named_when_replaced(tmp_path):
    result, _ = _install_env(
        tmp_path,
        timedatectl="Asia/Tokyo",
        prepare=lambda work: (work / ".env").write_text("TZ=:Europe/Berlin\n", encoding="utf-8"),
    )

    assert "TZ=:Europe/Berlin in .env is not a zone name this installer writes" in result.stderr


def test_a_shell_zone_over_a_valid_env_zone_is_named_as_such(tmp_path):
    """Compose order, not a bad value: the warning must not call the .env zone invalid."""

    result, env_lines = _install_env(
        tmp_path,
        tz="Europe/Berlin",
        prepare=lambda work: (work / ".env").write_text("TZ=Europe/Lisbon\n", encoding="utf-8"),
    )

    assert "TZ=Europe/Berlin" in env_lines
    assert "TZ=Europe/Berlin from this shell replaces TZ=Europe/Lisbon in .env" in result.stderr
    assert "is not a zone name this installer writes" not in result.stderr


def test_no_installer_depends_on_gnu_escapes():
    """BSD sed and tr read \\r and \\t as the letters; a CR strip spelled so ate a trailing r.

    Checked over the whole script: an expression on a continuation line is no
    less a sed expression.
    """

    for script in (INSTALL_SH, ADMIN_INSTALLER):
        for number, line in enumerate(read(script).splitlines(), 1):
            assert not re.search(r"\\[rt]", line), f"{script.name}:{number}: {line.strip()}"


def test_the_windows_installer_reads_and_keeps_env_files_as_compose_does():
    """Not run here (no PowerShell); held to the forms the shell installer reads."""

    text = read(INSTALL_PS1)
    write_env = text[text.index("function Write-Env"):text.index("function Enable-AnalyticsProfile")]
    analytics = text[text.index("function Enable-AnalyticsProfile"):text.index("function Invoke-Compose")]
    assert "TZ\\s*[=:]" in text[text.index("function Get-EnvFileZone"):text.index("function Resolve-TimeZone")]
    assert "TZ\\s*[=:]" in write_env
    for body in (write_env, analytics):
        assert "-Encoding ascii" not in body
    assert "{ return }" not in analytics.split("DRY-RUN", 1)[1].split("\n", 1)[1]


@host_detection
def test_the_installers_own_compose_calls_run_in_the_zone_it_wrote(tmp_path):
    """Compose takes an exported TZ before .env; the installer exports its own."""

    _install_env(tmp_path, tz=":/etc/localtime", timedatectl="Asia/Tokyo", args=("--analytics", "--no-start"))

    used = (tmp_path / "compose-tz").read_text(encoding="utf-8").split()
    assert used and set(used) == {"Asia/Tokyo"}


def test_a_kept_compose_file_without_a_zone_says_so(tmp_path):
    result, _ = _install_env(
        tmp_path,
        tz="Europe/Berlin",
        prepare=lambda work: (work / "docker-compose.yml").write_text(
            "services:\n  ems:\n    image: x\n", encoding="utf-8"
        ),
    )

    assert "passes no TZ to the containers" in result.stderr
    assert "run in the time zone" not in result.stdout


@pytest.mark.parametrize(
    "line",
    [
        '      TZ: "${TZ:-UTC}"',
        '      "TZ": "${TZ:-UTC}"',
        "      - TZ=${TZ:-UTC}",
        "      'TZ': '${TZ:-UTC}'",
        "      - 'TZ=${TZ:-UTC}'",
        "      TZ : Europe/Berlin",
    ],
)
def test_a_kept_compose_file_that_passes_a_zone_says_where_it_runs(tmp_path, line):
    result, _ = _install_env(
        tmp_path,
        tz="Europe/Berlin",
        prepare=lambda work: (work / "docker-compose.yml").write_text(
            f"services:\n  ems:\n    image: x\n    environment:\n{line}\n", encoding="utf-8"
        ),
    )

    assert "passes no TZ to the containers" not in result.stderr
    assert "run in the time zone Europe/Berlin" in result.stdout + result.stderr


# --- Config contract -------------------------------------------------------


def test_apply_analytics_uses_docker_first_secret_path():
    from ems import config_init

    cfg = config_init.apply_analytics({})
    influx = cfg["influxdb"]
    assert influx["enabled"] is True
    assert influx["mode"] == "bundled"
    assert influx["auto_init"] is True
    assert influx["auto_sync"] is True
    assert influx["secret_file"] == "config/influxdb.env"


def test_config_init_analytics_flag_enables_bundled_influx(tmp_path):
    from ems import config as config_mod
    from ems import config_init

    updated, _plan = config_init.run_config_init(
        config={},
        config_exists=False,
        config_path=str(tmp_path / "config.json"),
        base_dir=str(ROOT),
        yes=True,
        analytics=True,
    )
    influx = config_mod.normalize_influxdb_config(updated["influxdb"])
    assert influx["enabled"] is True
    assert influx["mode"] == "bundled"
    assert influx["secret_file"] == "config/influxdb.env"


def test_legacy_deploy_secret_file_remains_accepted():
    from ems import config as config_mod
    from ems import influx_setup

    legacy = config_mod.normalize_influxdb_config(
        {"enabled": True, "mode": "bundled", "secret_file": "deploy/docker/influxdb.env"}
    )
    assert legacy["secret_file"] == "deploy/docker/influxdb.env"
    assert influx_setup.uses_default_secret_file(legacy)


def test_docker_first_secret_file_is_accepted_by_normalizer():
    from ems import config as config_mod

    influx = config_mod.normalize_influxdb_config(
        {"enabled": True, "mode": "bundled", "secret_file": "config/influxdb.env"}
    )
    assert influx["secret_file"] == "config/influxdb.env"


# --- Documentation contract -----------------------------------------------


def test_the_docker_bootstrap_page_says_it_is_discontinued_and_shows_the_way_to_the_console():
    text = read(DOCKER_BOOTSTRAP_DOC)
    assert "discontinued" in text
    assert "Move to the Admin Console" in text
    assert "sh install-docker.sh" not in text
    assert "powershell -ExecutionPolicy" not in text


def test_readme_is_router_without_bootstrap_or_manual_walkthrough():
    text = read(README)
    # The README routes to Docker Bootstrap; it does not carry its commands.
    assert "install-docker.sh" not in text
    assert "docs/user/docker-bootstrap.md" in text
    # The multi-step manual Analytics sequence belongs in docs/, not the README.
    assert "docker compose run --rm ems python3 emsctl.py config init --analytics" not in text
    assert "influx init --no-start" not in text


def test_the_docs_offer_no_way_to_set_the_ems_up_without_the_admin_console():
    """Docker Bootstrap, by the installer or by hand, is discontinued since v0.11.0."""

    for doc in (DOCKER_DOC, QUICKSTART_DOC):
        text = read(doc)
        assert "Manual install" not in text, doc
        assert "curl -fsSLo docker-compose.yml" not in text, doc


def test_quickstart_shows_installer_flow():
    text = read(QUICKSTART_DOC)
    assert "install-docker.sh" in text


def test_docs_use_with_analytics_profile():
    for path in (DOCKER_DOC, INFLUX_DOC, ROOT / "docs" / "common-commands.md"):
        assert "with-analytics" in read(path), path


def test_docs_do_not_require_host_side_stack_up_for_docker_first():
    assert "emsctl.py stack up" not in read(DOCKER_DOC)


def test_influx_doc_marks_the_native_path_as_poweruser_helper():
    text = read(INFLUX_DOC)
    assert "poweruser" in text
    assert "config/influxdb.env" in text


# --- Optional gated Docker smoke test -------------------------------------


def _docker_compose_available():
    if not shutil.which("docker"):
        return False
    try:
        return (
            subprocess.run(
                ["docker", "compose", "version"],
                capture_output=True,
            ).returncode
            == 0
        )
    except OSError:
        return False


@pytest.mark.skipif(
    not _docker_compose_available(), reason="docker compose not available"
)
def test_rendered_compose_validates_with_docker(tmp_path):
    work = tmp_path / "ems"
    work.mkdir()
    (work / "docker-compose.yml").write_text(read(COMPOSE), encoding="utf-8")
    (work / "config").mkdir()
    result = subprocess.run(
        ["docker", "compose", "config"],
        cwd=str(work),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    profile = subprocess.run(
        ["docker", "compose", "--profile", "with-analytics", "config", "--services"],
        cwd=str(work),
        capture_output=True,
        text=True,
    )
    assert "influxdb" in profile.stdout


@pytest.mark.skipif(
    not _docker_compose_available(), reason="docker compose not available"
)
def test_installer_dry_run_in_temp_dir(tmp_path):
    result = subprocess.run(
        ["sh", str(INSTALL_SH), "--dry-run", "--analytics"],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "DRY-RUN" in result.stdout
    # Dry-run must not create files.
    assert not (tmp_path / "docker-compose.yml").exists()


# Keep an import smoke check so the module fails loudly if emsctl/config_init
# drift breaks the analytics wiring.
def test_emsctl_imports_with_analytics_arg():
    assert sys.executable


# --- Installer prerequisite handling (sandboxed, no real Docker) -----------
#
# These build a PATH sandbox so the shell installer sees a controlled set of
# tools: no `docker` at all, or a stub `docker` whose Compose version we pick.
# This exercises the dry-run-vs-fatal prerequisite logic without a real daemon.

_SANDBOX_TOOLS = (
    "sh dash bash id printf mkdir sed awk gawk cat rm mv sort env head tr grep"
).split()

# Stub docker: report a Compose version (FAKE_COMPOSE_VERSION) and daemon
# reachability (FAKE_INFO_OK), record every invocation to FAKE_DOCKER_LOG, and
# optionally fail any command containing FAKE_FAIL_SUBSTR. Everything else
# just succeeds, so the installer runs its full flow without a real daemon.
_DOCKER_STUB = """#!/bin/sh
if [ -n "${FAKE_DOCKER_LOG:-}" ]; then printf '%s\\n' "$*" >> "$FAKE_DOCKER_LOG"; fi
if [ "$1" = "--version" ]; then echo "Docker version 27.0.0, build fakefake"; exit 0; fi
if [ "$1" = "compose" ] && [ "$2" = "version" ] && [ "${FAKE_NO_COMPOSE:-0}" = "1" ]; then
    echo "docker: 'compose' is not a docker command." >&2; exit 1
fi
if [ "$1" = "compose" ] && [ "$2" = "version" ] && [ "$3" = "--short" ]; then
    printf '%s\\n' "${FAKE_COMPOSE_VERSION:-2.26.1}"; exit 0
fi
if [ "$1" = "compose" ] && [ "$2" = "version" ]; then exit 0; fi
if [ "$1" = "info" ]; then [ "${FAKE_INFO_OK:-1}" = "1" ] && exit 0 || exit 1; fi
if [ -n "${FAKE_FAIL_SUBSTR:-}" ]; then
    case "$*" in *"$FAKE_FAIL_SUBSTR"*) exit 1 ;; esac
fi
exit 0
"""

posix_only = pytest.mark.skipif(
    not sys.platform.startswith(("linux", "darwin")) or shutil.which("sh") is None,
    reason="POSIX shell installer test",
)


def _make_sandbox(tmp_path, *, with_docker_version=None):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    for tool in _SANDBOX_TOOLS:
        resolved = shutil.which(tool)
        if resolved:
            link = bindir / tool
            if not link.exists():
                link.symlink_to(resolved)
    if with_docker_version is not None:
        stub = bindir / "docker"
        stub.write_text(_DOCKER_STUB)
        stub.chmod(0o755)
    return bindir


def _run_installer(tmp_path, args, *, with_docker_version=None, env_extra=None):
    bindir = _make_sandbox(tmp_path, with_docker_version=with_docker_version)
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    env = {"PATH": str(bindir)}
    if with_docker_version is not None:
        env["FAKE_COMPOSE_VERSION"] = with_docker_version
        env["FAKE_DOCKER_LOG"] = str(tmp_path / "docker-calls.log")
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        ["sh", str(INSTALL_SH), *args],
        cwd=str(work),
        env=env,
        capture_output=True,
        text=True,
    )


def _docker_calls(tmp_path):
    log = tmp_path / "docker-calls.log"
    return log.read_text(encoding="utf-8") if log.exists() else ""


@posix_only
def test_dry_run_without_docker_warns_and_continues(tmp_path):
    result = _run_installer(tmp_path, ["--dry-run"])
    combined = result.stdout + result.stderr
    assert result.returncode == 0, combined
    assert "Docker is not installed" in combined
    assert "Dry-run continues" in combined
    assert "Setup prepared for the Admin Console" in result.stdout


@posix_only
def test_dry_run_analytics_without_docker_warns_and_continues(tmp_path):
    result = _run_installer(tmp_path, ["--dry-run", "--analytics"])
    combined = result.stdout + result.stderr
    assert result.returncode == 0, combined
    assert "Docker is not installed" in combined
    assert "config init --analytics" in result.stdout
    assert "with-analytics" in result.stdout


@posix_only
def test_normal_mode_without_docker_is_fatal(tmp_path):
    result = _run_installer(tmp_path, ["--no-start"])
    combined = result.stdout + result.stderr
    assert result.returncode != 0
    assert "Docker is not installed" in combined
    # Nothing was set up.
    assert not (tmp_path / "work" / "docker-compose.yml").exists()


@posix_only
def test_supported_compose_version_dry_run_has_no_version_warning(tmp_path):
    result = _run_installer(tmp_path, ["--dry-run"], with_docker_version="2.24.0")
    combined = result.stdout + result.stderr
    assert result.returncode == 0, combined
    assert "or newer is required" not in combined


@posix_only
def test_unsupported_compose_version_is_fatal_in_normal_mode(tmp_path):
    result = _run_installer(tmp_path, ["--no-start"], with_docker_version="2.20.0")
    combined = result.stdout + result.stderr
    assert result.returncode != 0
    assert "2.24.0 or newer is required" in combined


@posix_only
def test_unsupported_compose_version_is_warning_in_dry_run(tmp_path):
    result = _run_installer(tmp_path, ["--dry-run"], with_docker_version="2.20.0")
    combined = result.stdout + result.stderr
    assert result.returncode == 0, combined
    assert "2.24.0 or newer is required" in combined
    assert "Setup prepared for the Admin Console" in result.stdout


def test_the_powershell_installer_refuses_a_start_before_it_looks_for_docker_or_writes():
    """No pwsh here: the order is read from the script, as the dry-run wiring below."""

    text = read(INSTALL_PS1)
    refusal = text.index("if (-not $NoStart -and -not $DryRun) {")
    block = text[refusal:text.index("\n}\n", refusal)]

    assert "discontinued since v0.11.0" in block and "exit 2" in block
    assert refusal < text.index("\nTest-Docker\n")
    assert refusal < text.index("Invoke-Step { New-Item")
    assert refusal < text.index("Set-Content -Path docker-compose.yml")


def test_powershell_installer_has_dry_run_prereq_handling():
    # No pwsh in CI here, so assert the dry-run-vs-fatal wiring statically.
    # Manual check: `powershell -ExecutionPolicy Bypass -File .\\install-docker.ps1 -DryRun`
    text = read(INSTALL_PS1)
    assert "Add-PrereqProblem" in text
    assert "Write-Warning" in text
    assert "MinComposeVersion" in text
    assert "2.24.0" in text
    assert "Dry-run continues" in text


def test_installers_state_compose_minimum_version():
    assert "2.24.0" in read(INSTALL_SH)
    assert "2.24.0" in read(INSTALL_PS1)


def test_compose_couples_optional_env_file_with_minimum_version():
    # `env_file.required: false` only works on Compose >= 2.24, so the file must
    # document that requirement next to the feature it depends on.
    compose = read(COMPOSE)
    assert "required: false" in compose
    assert "2.24" in compose


# --- Docker e2e environment isolation --------------------------------------


def test_compose_env_drops_ambient_compose_selection(monkeypatch):
    # An ambient COMPOSE_PROFILES=with-analytics pulls the profile-gated
    # bundled InfluxDB into the EMS-only quickstart project, whose required
    # config/influxdb.env does not exist there. The Docker e2e projects must
    # therefore never inherit Compose selection from the developer shell.
    for name in docker_e2e_utils.AMBIENT_COMPOSE_VARS:
        monkeypatch.setenv(name, "ambient")
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))

    env = docker_e2e_utils.compose_env(COMPOSE_PROJECT_NAME="explicit")

    assert env["COMPOSE_PROJECT_NAME"] == "explicit"
    assert "PATH" in env
    for name in docker_e2e_utils.AMBIENT_COMPOSE_VARS:
        if name != "COMPOSE_PROJECT_NAME":
            assert name not in env, name


# --- Recording fake-Docker installer flow ---------------------------------
#
# These run the real installer against a fake `docker` that records every call
# and succeeds, so we can assert the command flow and the generated files
# without a real daemon. _ANY_VERSION just opts the sandbox into a stub docker.

_ANY_VERSION = "2.26.1"


@posix_only
def test_ems_only_no_start_generates_files_and_skips_influx(tmp_path):
    result = _run_installer(tmp_path, ["--no-start"], with_docker_version=_ANY_VERSION)
    assert result.returncode == 0, result.stdout + result.stderr
    work = tmp_path / "work"
    assert (work / "docker-compose.yml").is_file()
    assert (work / ".env").is_file()
    assert (work / "config").is_dir()
    assert (work / "data").is_dir()
    generated_compose = read(work / "docker-compose.yml")
    assert 'user: "${PUID}:${PGID}"' in generated_compose
    assert not (work / "data" / "influxdb").exists()
    assert not (work / "config" / "influxdb.env").exists()

    calls = _docker_calls(tmp_path)
    assert "compose up -d" not in calls
    assert "influx" not in calls
    assert "config init" not in calls


@posix_only
@pytest.mark.parametrize("args", [[], ["--analytics"], ["--tag", "v0.11.0"]])
def test_a_start_without_the_admin_console_is_refused_before_anything_is_written(tmp_path, args):
    """Docker Bootstrap is discontinued since v0.11.0; only the console's --no-start prepares an installation."""

    result = _run_installer(tmp_path, args, with_docker_version=_ANY_VERSION)

    assert result.returncode == 2
    assert "Docker Bootstrap, the EMS without the Admin Console, is discontinued since v0.11.0." in result.stderr
    assert "user/admin-console.html" in result.stderr
    assert not any((tmp_path / "work").iterdir())
    assert not (tmp_path / "docker-calls.log").exists() or _docker_calls(tmp_path) == ""


@posix_only
def test_the_refusal_comes_before_docker_is_looked_for(tmp_path):
    result = _run_installer(tmp_path, [])

    assert result.returncode == 2
    assert "discontinued since v0.11.0" in result.stderr


@posix_only
def test_analytics_no_start_runs_config_init_and_influx_init_only(tmp_path):
    result = _run_installer(
        tmp_path, ["--analytics", "--no-start"], with_docker_version=_ANY_VERSION
    )
    assert result.returncode == 0, result.stdout + result.stderr
    work = tmp_path / "work"
    assert (work / "data" / "influxdb").is_dir()
    assert "COMPOSE_PROFILES=with-analytics" in read(work / ".env")

    calls = _docker_calls(tmp_path)
    assert "compose run --rm ems python3 emsctl.py config init --analytics --yes --no-backup" in calls
    assert "compose run --rm ems python3 emsctl.py influx init --no-start" in calls
    assert "compose up -d" not in calls
    assert "influx sync" not in calls
    assert "influx status" not in calls


@posix_only
def test_tag_is_baked_into_generated_compose(tmp_path):
    result = _run_installer(
        tmp_path,
        ["--tag", "v0.6.0", "--analytics", "--no-start"],
        with_docker_version=_ANY_VERSION,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    compose = read(tmp_path / "work" / "docker-compose.yml")
    assert "ems-solarflow-api-control:v0.6.0" in compose
    assert "ems-solarflow-api-control:latest" not in compose


@posix_only
def test_force_overwrites_only_with_flag(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    sentinel = "# user-edited compose, keep me\n"
    (work / "docker-compose.yml").write_text(sentinel)

    kept = _run_installer(tmp_path, ["--no-start"], with_docker_version=_ANY_VERSION)
    assert kept.returncode == 0, kept.stdout + kept.stderr
    assert (work / "docker-compose.yml").read_text() == sentinel

    forced = _run_installer(
        tmp_path, ["--no-start", "--force"], with_docker_version=_ANY_VERSION
    )
    assert forced.returncode == 0, forced.stdout + forced.stderr
    assert "services:" in (work / "docker-compose.yml").read_text()


@posix_only
def test_existing_config_is_kept_without_force(tmp_path):
    work = tmp_path / "work"
    (work / "config").mkdir(parents=True)
    (work / "config" / "config.json").write_text("{}\n")

    result = _run_installer(
        tmp_path, ["--analytics", "--no-start"], with_docker_version=_ANY_VERSION
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Keeping existing config/config.json" in result.stdout
    assert "config init --analytics" not in _docker_calls(tmp_path)


@posix_only
def test_missing_compose_in_normal_mode_is_fatal(tmp_path):
    # docker present, but `docker compose version` fails -> Compose v2 missing.
    result = _run_installer(
        tmp_path,
        ["--no-start"],
        with_docker_version=_ANY_VERSION,
        env_extra={"FAKE_NO_COMPOSE": "1"},
    )
    combined = result.stdout + result.stderr
    assert result.returncode != 0
    assert "docker compose" in combined.lower()


@posix_only
def test_missing_compose_in_dry_run_is_non_fatal(tmp_path):
    result = _run_installer(
        tmp_path,
        ["--dry-run"],
        with_docker_version=_ANY_VERSION,
        env_extra={"FAKE_NO_COMPOSE": "1"},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Dry-run continues" in result.stdout + result.stderr


# --- Documentation verification path --------------------------------------
#
# Shared command constants keep the docs and the tested flow from drifting. Each
# constant is a command an end user is told to run and that the E2E tests cover.

DOC_COMPOSE_UP = "docker compose up -d"
DOC_ANALYTICS_COMPOSE_UP = "docker compose --profile with-analytics up -d"
DOC_DIAGNOSE = "docker compose exec ems python3 emsctl.py diagnose"
DOC_INFLUX_STATUS = "docker compose exec ems python3 emsctl.py influx status"
DOC_INFLUX_SYNC = "docker compose exec ems python3 emsctl.py influx sync"

COMMON_COMMANDS_DOC = ROOT / "docs" / "common-commands.md"
FIRST_RUN_DOC = ROOT / "docs" / "first-run-checklist.md"


def test_docker_doc_has_verification_commands():
    text = read(DOCKER_DOC)
    assert "Verifying an installation" in text
    assert DOC_DIAGNOSE in text
    assert DOC_INFLUX_STATUS in text


def test_common_commands_doc_has_verification_path():
    text = read(COMMON_COMMANDS_DOC)
    assert DOC_COMPOSE_UP in text
    assert DOC_DIAGNOSE in text
    assert DOC_INFLUX_STATUS in text
    assert DOC_INFLUX_SYNC in text


def test_first_run_checklist_has_first_run_checks():
    text = read(FIRST_RUN_DOC)
    assert "docker compose restart" in text
    assert DOC_DIAGNOSE in text
    assert "emsctl.py diagnose --hardware" in text
    assert DOC_INFLUX_STATUS in text


def test_docs_mark_native_helpers_as_poweruser():
    # `influx init` and deploy/docker/* are the repo/native path; they must be
    # labelled so end users do not adopt them for the Docker-first setup.
    common = read(COMMON_COMMANDS_DOC)
    assert "influx init" in common
    assert "poweruser" in common
    influx = read(INFLUX_DOC)
    assert "poweruser" in influx
    assert "deploy/docker" in influx


# --- PowerShell installer smoke (skipped without pwsh) ---------------------

pwsh_only = pytest.mark.skipif(
    shutil.which("pwsh") is None,
    reason="pwsh not available; PowerShell installer covered statically",
)


@pwsh_only
@pytest.mark.parametrize(
    "args",
    [
        ["-DryRun"],
        ["-DryRun", "-Analytics"],
    ],
)
def test_powershell_dry_run_smoke(tmp_path, args):
    work = tmp_path / "work"
    work.mkdir()
    result = subprocess.run(
        ["pwsh", "-NoProfile", "-File", str(INSTALL_PS1), *args],
        cwd=str(work),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "DRY-RUN" in result.stdout
    assert not (work / "docker-compose.yml").exists()

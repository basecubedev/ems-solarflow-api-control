# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Contract tests for the installable Admin Console bootstrap.

These keep the no-Git installer, the published-image runtime Compose files, and
the Docker publish workflow honest without a real daemon. The one test that
generates and validates Compose is gated behind Docker availability.
"""

import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from docker_e2e_utils import docker_compose_ready

from appliance.admin_deployment import ADMIN_RESTART_POLICY, INSTALLER_MARKER

pytestmark = [
    pytest.mark.admin,
    pytest.mark.setup,
    pytest.mark.contract,
    pytest.mark.simulation,
]

ROOT = Path(__file__).resolve().parents[1]
DEPLOY_ADMIN_DIR = ROOT / "deploy" / "admin"
INSTALLER = DEPLOY_ADMIN_DIR / "install-admin-console.sh"
RUNTIME_COMPOSE = DEPLOY_ADMIN_DIR / "docker-compose.runtime.yml"
RUNTIME_BRIDGE = DEPLOY_ADMIN_DIR / "docker-compose.runtime.bridge.yml"
RUNTIME_DISCOVERY = DEPLOY_ADMIN_DIR / "docker-compose.runtime.discovery-only.yml"
PUBLISH_WORKFLOW = ROOT / ".github" / "workflows" / "docker-publish.yml"

ADMIN_IMAGE = "ghcr.io/basecubedev/ems-solarflow-admin"


def read(path):
    return path.read_text(encoding="utf-8")


# --- Installer script contract --------------------------------------------


def test_admin_installer_exists_and_is_posix_shell():
    assert INSTALLER.is_file()
    assert INSTALLER.stat().st_mode & stat.S_IXUSR
    result = subprocess.run(
        ["sh", "-n", str(INSTALLER)], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


def test_admin_installer_help_lists_documented_flags():
    result = subprocess.run(
        ["sh", str(INSTALLER), "--help"], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    for flag in (
        "--tag",
        "--bridge",
        "--bind",
        "--port",
        "--discovery-only",
        "--no-start",
        "--dry-run",
        "--force",
        "--help",
    ):
        assert flag in result.stdout, flag
    # Host networking is the documented default; --hostnet is not a user flag.
    assert "--hostnet" not in result.stdout


def test_admin_installer_declares_all_flags_in_parser():
    text = read(INSTALLER)
    for flag in (
        "--tag",
        "--bridge",
        "--bind",
        "--port",
        "--discovery-only",
        "--no-start",
        "--dry-run",
        "--force",
        "--install-dir",
    ):
        assert flag in text, flag


def test_admin_installer_defaults_to_host_networking():
    text = read(INSTALLER)
    assert "network_mode: host" in text
    assert "--bridge" in text


def test_admin_installer_supports_bridge_mode():
    text = read(INSTALLER)
    assert "--bridge" in text
    assert "127.0.0.1" in text
    assert "EMS_ADMIN_BIND" in text or "127.0.0.1:8090:8090" in text
    bridge = text.split('if [ "$NETWORK" = "bridge" ]; then', 1)
    assert len(bridge) == 2
    assert '"host.docker.internal:host-gateway"' in text
    assert "EMS_ADMIN_EMS_HOST" not in text


def test_admin_installer_accepts_hostnet_as_compat_noop():
    # The old flag is still accepted so existing scripts do not break, but it is
    # documented only as a compatibility alias, not the primary path.
    text = read(INSTALLER)
    assert "--hostnet" in text
    assert "Host networking is already the default." in text


def test_admin_installer_mentions_no_git_runtime_path():
    text = read(INSTALLER)
    assert ADMIN_IMAGE in text
    assert "docker-compose.admin.yml" in text
    assert "EMS_INSTALL_DIR" in text
    assert "EMS_ADMIN_DATA_DIR" in text
    assert "DOCKER_GID" in text
    # No repository checkout is required for the end-user path.
    assert "git clone" not in text


def test_admin_installer_creates_admin_data_layout():
    text = read(INSTALLER)
    for sub in ("releases", "state", "staging", "backups"):
        assert f"data/admin/{sub}" in text, sub
    assert "mkdir -p" in text


def test_admin_installer_creates_config_dir_for_shared_password():
    # config/ must exist so the Admin Console can create config/dashboard-auth.json
    # before EMS or config/config.json exist (fresh install).
    text = read(INSTALLER)
    make_dirs = text.split("make_dirs()", 1)[1].split("}", 1)[0]
    assert "config" in make_dirs


def test_admin_installer_does_not_generate_password_or_token():
    # Auth is created in the browser (first visitor wins); the installer must not
    # bake a password, an env password, or a setup token.
    text = read(INSTALLER)
    assert "dashboard-auth.json" not in text
    assert "set-password" not in text
    assert "SETUP_TOKEN" not in text
    assert "ADMIN_PASSWORD" not in text


def test_admin_installer_help_lists_https_flags():
    result = subprocess.run(
        ["sh", str(INSTALLER), "--help"], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    for flag in ("--https", "--https-port", "--https-bind", "--no-https-auto-generate"):
        assert flag in result.stdout, flag


def test_admin_installer_declares_https_env_keys():
    text = read(INSTALLER)
    for key in (
        "EMS_ADMIN_HTTPS_ENABLED",
        "EMS_ADMIN_HTTPS_PORT",
        "EMS_ADMIN_HTTPS_CERT_FILE",
        "EMS_ADMIN_HTTPS_KEY_FILE",
        "EMS_ADMIN_HTTPS_AUTO_GENERATE",
    ):
        assert key in text, key
    # Default generated cert/key paths under the EMS install root.
    assert "config/admin.crt" in text
    assert "config/admin.key" in text


def test_admin_installer_declares_admin_update_metadata():
    # Non-secret identity so the Admin Console can update itself before a Guided
    # EMS Upgrade. The target image is always derived server-side from a tag.
    text = read(INSTALLER)
    for key in (
        "EMS_ADMIN_IMAGE",
        "EMS_ADMIN_TAG",
        "EMS_ADMIN_COMPOSE_FILE",
        "EMS_ADMIN_COMPOSE_SERVICE",
        "EMS_ADMIN_CONTAINER_NAME",
    ):
        assert key in text, key
    # A stable container name so the self-update can recreate the Admin service,
    # and a distinct compose service name for `docker compose up <service>`.
    assert "container_name:" in text
    assert 'CONTAINER_NAME="ems-solarflow-admin"' in text
    assert 'COMPOSE_SERVICE="ems-solarflow-admin"' in text


def test_admin_installer_generates_admin_update_metadata(tmp_path):
    # --no-start writes the compose without needing a Docker daemon.
    work = tmp_path / "work"
    work.mkdir()
    result = subprocess.run(
        ["sh", str(INSTALLER), "--no-start", "--install-dir", str(work)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    text = read(work / "docker-compose.admin.yml")
    assert "container_name: ems-solarflow-admin" in text
    assert 'EMS_ADMIN_IMAGE: "' + ADMIN_IMAGE + '"' in text
    assert f"image: {ADMIN_IMAGE}:stable" in text
    assert 'EMS_ADMIN_TAG: "stable"' in text
    assert "EMS_ADMIN_COMPOSE_FILE:" in text
    assert "docker-compose.admin.yml" in text
    assert 'EMS_ADMIN_COMPOSE_SERVICE: "ems-solarflow-admin"' in text
    assert 'EMS_ADMIN_CONTAINER_NAME: "ems-solarflow-admin"' in text
    # The recorded env file also carries the reference identity.
    env_text = read(work / ".env.admin")
    assert "EMS_ADMIN_IMAGE=" + ADMIN_IMAGE in env_text
    assert "EMS_ADMIN_COMPOSE_SERVICE=ems-solarflow-admin" in env_text
    assert "EMS_ADMIN_CONTAINER_NAME=ems-solarflow-admin" in env_text


def test_admin_installer_bakes_the_zone_it_was_given_into_the_admin(tmp_path):
    """The Admin runs the EMS installer and compose, which take the zone from it."""

    work = tmp_path / "work"
    work.mkdir()
    result = subprocess.run(
        ["sh", str(INSTALLER), "--no-start", "--install-dir", str(work)],
        capture_output=True,
        text=True,
        env={**os.environ, "TZ": "Europe/Berlin"},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    text = read(work / "docker-compose.admin.yml")
    environment = text.split("    environment:\n", 1)[1].split("    volumes:", 1)[0]
    assert '      EMS_TIMEZONE: "Europe/Berlin"\n' in environment
    assert "\n      TZ:" not in environment
    assert "TZ=Europe/Berlin" in read(work / ".env.admin").splitlines()


def _run_admin_installer(work, shell_zone, *extra, host=None):
    env = {key: value for key, value in os.environ.items() if key != "TZ"}
    if shell_zone:
        env["TZ"] = shell_zone
    if host is not None:
        env["PATH"] = f"{host}{os.pathsep}{env.get('PATH', '')}"
    return subprocess.run(
        ["sh", str(INSTALLER), "--no-start", "--install-dir", str(work), *extra],
        capture_output=True,
        text=True,
        env=env,
    )


@pytest.mark.parametrize(
    ("shell_zone", "kept", "message"),
    [
        ("Europe/Berlin", "Europe/Lisbon", "TZ=Europe/Berlin from this shell is used instead of TZ=Europe/Lisbon in .env.admin"),
        (None, ":Europe/Berlin", "TZ=:Europe/Berlin in .env.admin is not a zone name this installer writes"),
    ],
)
def test_admin_installer_names_a_zone_it_replaces(tmp_path, shell_zone, kept, message):
    work = tmp_path / "work"
    work.mkdir()
    (work / ".env.admin").write_text(f"TZ={kept}\n", encoding="utf-8")

    result = _run_admin_installer(work, shell_zone, "--force")

    assert result.returncode == 0, result.stdout + result.stderr
    assert message in result.stderr


def _admin_zone(work):
    return read(work / "docker-compose.admin.yml").split("EMS_TIMEZONE: ", 1)[1].split("\n", 1)[0]


_ZONE_LINE = re.compile(r"\s*(export\s+)?TZ\s*[=:]")


def _env_admin_zones(work):
    return [line for line in read(work / ".env.admin").splitlines() if _ZONE_LINE.match(line)]


def test_admin_installer_says_a_kept_compose_keeps_its_zone(tmp_path):
    """Without --force the compose stays, and with it the zone baked into it."""

    work = tmp_path / "work"
    work.mkdir()
    assert _run_admin_installer(work, "Europe/Lisbon").returncode == 0

    result = _run_admin_installer(work, "Europe/Berlin")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "TZ=Europe/Berlin from this shell is not used: docker-compose.admin.yml is kept" in result.stderr
    assert "EMS_TIMEZONE there and TZ in .env.admin" in result.stderr
    assert "EMS deployments prepared before keep the TZ in their own .env" in result.stderr
    assert "replaces" not in result.stderr
    assert "Time zone:     Europe/Lisbon" in result.stdout + result.stderr
    assert _admin_zone(work) == '"Europe/Lisbon"'


@pytest.mark.parametrize(
    "kept_env",
    ["TZ=Europe/Lisbon\n", "", "export TZ=Europe/Lisbon\n", "LAST=1"],
    ids=["with-a-zone", "from-before-zones", "exported", "no-final-newline"],
)
def test_admin_installer_recreates_a_missing_compose_with_the_zone_it_was_given(tmp_path, kept_env):
    """The documented recovery for a missing compose: rerun with TZ set. The kept
    .env.admin follows, so a later --force does not take the old zone back."""

    work = tmp_path / "work"
    work.mkdir()
    assert _run_admin_installer(work, "Europe/Lisbon").returncode == 0
    (work / "docker-compose.admin.yml").unlink()
    env_admin = work / ".env.admin"
    kept = [line for line in read(env_admin).splitlines() if not line.startswith("TZ")]
    env_admin.write_text("\n".join(kept) + "\n" + kept_env, encoding="utf-8")

    result = _run_admin_installer(work, "Europe/Berlin")

    assert result.returncode == 0, result.stdout + result.stderr
    assert _admin_zone(work) == '"Europe/Berlin"'
    assert _env_admin_zones(work) == ["TZ=Europe/Berlin"]
    expected = kept + (["LAST=1"] if kept_env == "LAST=1" else [])
    assert [line for line in read(env_admin).splitlines() if not _ZONE_LINE.match(line)] == expected
    assert "is not used" not in result.stderr
    assert "No time zone could be read here" not in result.stderr


def test_admin_installer_keeps_the_mode_of_an_env_it_sets_the_zone_in(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    assert _run_admin_installer(work, "Europe/Lisbon").returncode == 0
    (work / "docker-compose.admin.yml").unlink()
    (work / ".env.admin").chmod(0o640)

    assert _run_admin_installer(work, "Europe/Berlin").returncode == 0

    assert stat.S_IMODE((work / ".env.admin").stat().st_mode) == 0o640
    assert _env_admin_zones(work) == ["TZ=Europe/Berlin"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes a read-only file anyway")
def test_admin_installer_finishes_when_it_cannot_set_the_zone_in_a_kept_env(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    assert _run_admin_installer(work, "Europe/Lisbon").returncode == 0
    (work / "docker-compose.admin.yml").unlink()
    (work / ".env.admin").chmod(0o444)

    result = _run_admin_installer(work, "Europe/Berlin")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Could not set TZ in .env.admin" in result.stderr
    assert all(line.startswith("warning: ") for line in result.stderr.splitlines()), result.stderr
    assert not list(work.glob(".env.admin.tz.*"))


def test_admin_installer_leaves_the_zone_in_a_kept_env_alone_when_the_compose_stays(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    assert _run_admin_installer(work, "Europe/Lisbon").returncode == 0
    env_admin = work / ".env.admin"
    env_admin.write_text(read(env_admin).replace("TZ=Europe/Lisbon", "TZ=Asia/Tokyo"), encoding="utf-8")

    assert _run_admin_installer(work, "Europe/Berlin").returncode == 0

    assert _env_admin_zones(work) == ["TZ=Asia/Tokyo"]


@pytest.mark.parametrize(
    "line",
    [
        "      EMS_TIMEZONE: Europe/Lisbon",
        "      EMS_TIMEZONE: 'Europe/Lisbon'",
        '      EMS_TIMEZONE: "Europe/Lisbon" # set by hand',
        '      "EMS_TIMEZONE": "Europe/Lisbon"',
        "      - EMS_TIMEZONE=Europe/Lisbon",
        '      - "EMS_TIMEZONE=Europe/Lisbon"',
        "      - 'EMS_TIMEZONE=Europe/Lisbon' # set by hand",
        "      'EMS_TIMEZONE': 'Europe/Lisbon'",
        "      EMS_TIMEZONE : Europe/Lisbon",
        "      EMS_TIMEZONE: Europe/Lisbon\t# set by hand",
        '      EMS_TIMEZONE: " Europe/Lisbon"',
        '      EMS_TIMEZONE: "Europe/Lisbon\t"',
        '      - "EMS_TIMEZONE=Europe/Lisbon "',
        "      EMS_TIMEZONE: Europe/Lisbon   ",
        "      - EMS_TIMEZONE=Europe/Lisbon # set by hand",
        "      - EMS_TIMEZONE= Europe/Lisbon",
        "      - 'EMS_TIMEZONE=Europe/Lisbon' # set by 'me'",
        '      - "EMS_TIMEZONE=Europe/Lisbon" # was "UTC"',
    ],
)
def test_admin_installer_reads_the_zone_of_a_kept_compose_in_any_form_compose_reads(tmp_path, line):
    work = tmp_path / "work"
    work.mkdir()
    assert _run_admin_installer(work, "Europe/Lisbon").returncode == 0
    compose = work / "docker-compose.admin.yml"
    compose.write_text(
        "\n".join(
            line if text.strip().startswith("EMS_TIMEZONE:") else text
            for text in read(compose).splitlines()
        )
        + "\n",
        encoding="utf-8",
    )
    (work / ".env.admin").unlink()

    result = _run_admin_installer(work, None)

    assert result.returncode == 0, result.stdout + result.stderr
    assert _env_admin_zones(work) == ["TZ=Europe/Lisbon"]
    assert "records no time zone" not in result.stderr


def test_admin_installer_reads_the_zone_of_a_kept_compose_with_windows_line_endings(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    assert _run_admin_installer(work, "Europe/Lisbon").returncode == 0
    compose = work / "docker-compose.admin.yml"
    compose.write_bytes(read(compose).replace("\n", "\r\n").encode("utf-8"))
    (work / ".env.admin").unlink()

    result = _run_admin_installer(work, None)

    assert result.returncode == 0, result.stdout + result.stderr
    assert _env_admin_zones(work) == ["TZ=Europe/Lisbon"]


def test_admin_installer_help_lists_every_option_before_its_environment():
    result = subprocess.run(["sh", str(INSTALLER), "--help"], capture_output=True, text=True)

    options, _, environment = result.stdout.partition("Environment:")
    assert "--help" in options
    assert "--help" not in environment
    assert "TZ" in environment


def test_admin_installer_recreates_a_missing_env_with_the_zone_the_compose_keeps(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    assert _run_admin_installer(work, "Europe/Lisbon").returncode == 0
    (work / ".env.admin").unlink()

    result = _run_admin_installer(work, "Europe/Berlin")

    assert result.returncode == 0, result.stdout + result.stderr
    assert _env_admin_zones(work) == ["TZ=Europe/Lisbon"]
    assert "Time zone:     Europe/Lisbon" in result.stdout + result.stderr


@pytest.mark.parametrize("baked", ['"Europe\\\\Berlin"', '"${HOME}"'])
def test_admin_installer_takes_no_zone_from_a_compose_that_holds_none(tmp_path, baked):
    work = tmp_path / "work"
    work.mkdir()
    assert _run_admin_installer(work, "Europe/Lisbon").returncode == 0
    compose = work / "docker-compose.admin.yml"
    compose.write_text(read(compose).replace('"Europe/Lisbon"', baked), encoding="utf-8")
    (work / ".env.admin").unlink()

    result = _run_admin_installer(work, None)

    assert result.returncode == 0, result.stdout + result.stderr
    assert _env_admin_zones(work) == []
    assert "records no time zone" in result.stderr
    assert "To record one, set EMS_TIMEZONE there and TZ in .env.admin" in result.stderr


def test_admin_installer_leaves_a_kept_env_untouched_when_it_already_names_the_zone(tmp_path):
    """Rewritten anyway, the TZ line moved to the end and the file's hash changed,
    and the appliance's Admin plans carry that hash."""

    work = tmp_path / "work"
    work.mkdir()
    assert _run_admin_installer(work, "Europe/Lisbon").returncode == 0
    (work / "docker-compose.admin.yml").unlink()
    env_admin = work / ".env.admin"
    lines = read(env_admin).splitlines()
    env_admin.write_text("\n".join(["TZ=Europe/Lisbon"] + [line for line in lines if not line.startswith("TZ=")]) + "\n", encoding="utf-8")
    before = env_admin.read_bytes()

    result = _run_admin_installer(work, "Europe/Lisbon")

    assert result.returncode == 0, result.stdout + result.stderr
    assert env_admin.read_bytes() == before
    assert "Set TZ in" not in result.stdout + result.stderr


@pytest.mark.parametrize(
    "line",
    [
        '      EMS_TIMEZONE: Europe/Lisbon"',
        "      - EMS_TIMEZONE=Europe/Lisbon'",
        '      - EMS_TIMEZONE="Europe/Lisbon"',
        "      - EMS_TIMEZONE='Europe/Lisbon'",
        "      - EMS_TIMEZONE = Europe/Lisbon",
        "      EMS_TIMEZONE: /Europe/Lisbon",
        "      EMS_TIMEZONE: \"'Europe/Lisbon'\"",
        "      EMS_TIMEZONE: null",
        "      EMS_TIMEZONE: NULL",
    ],
)
def test_admin_installer_reads_no_zone_where_compose_reads_none(tmp_path, line):
    """Compose keeps these quotes, names another key, passes a path or no
    value at all: what the Admin gets is no zone name, and saying
    Europe/Lisbon, or writing TZ=null, would hide that."""

    work = tmp_path / "work"
    work.mkdir()
    assert _run_admin_installer(work, "Europe/Lisbon").returncode == 0
    compose = work / "docker-compose.admin.yml"
    compose.write_text(
        "\n".join(
            line if text.strip().startswith("EMS_TIMEZONE:") else text
            for text in read(compose).splitlines()
        )
        + "\n",
        encoding="utf-8",
    )
    (work / ".env.admin").unlink()

    result = _run_admin_installer(work, None)

    assert result.returncode == 0, result.stdout + result.stderr
    assert _env_admin_zones(work) == []
    assert "records no time zone" in result.stderr


@pytest.mark.parametrize(
    ("compose_kept", "shell_zone"),
    [(False, ":/etc/localtime"), (True, ":/etc/localtime"), (True, "/usr/share/zoneinfo/Europe/Berlin")],
    ids=["fresh", "kept-compose", "kept-compose-path"],
)
def test_admin_installer_says_a_shell_tz_that_names_no_zone_is_not_used(tmp_path, compose_kept, shell_zone):
    work = tmp_path / "work"
    work.mkdir()
    if compose_kept:
        assert _run_admin_installer(work, "Europe/Lisbon").returncode == 0

    result = _run_admin_installer(work, shell_zone)

    assert result.returncode == 0, result.stdout + result.stderr
    assert f"TZ={shell_zone} does not name a time zone; it is not used." in result.stderr
    assert "To change the zone" not in result.stderr


def test_admin_installer_says_when_force_replaces_the_zone_of_the_compose(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    assert _run_admin_installer(work, "Europe/Lisbon").returncode == 0

    result = _run_admin_installer(work, "Europe/Berlin", "--force")

    assert result.returncode == 0, result.stdout + result.stderr
    assert (
        "--force replaces EMS_TIMEZONE=Europe/Lisbon in docker-compose.admin.yml with Europe/Berlin."
        in result.stderr
    )
    assert _admin_zone(work) == '"Europe/Berlin"'


@pytest.mark.parametrize("compose_before", [True, False], ids=["same-zone", "no-compose"])
def test_admin_installer_says_nothing_when_force_replaces_no_zone(tmp_path, compose_before):
    work = tmp_path / "work"
    work.mkdir()
    if compose_before:
        assert _run_admin_installer(work, "Europe/Lisbon").returncode == 0

    result = _run_admin_installer(work, "Europe/Lisbon", "--force")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "--force replaces" not in result.stderr


def _host(tmp_path, *, timezone_file=None, localtime=None):
    """PATH stubs for a host whose zone sources answer as given, or not at all."""

    bin_dir = tmp_path / "host-bin"
    bin_dir.mkdir()

    def tool(name, path, answer):
        reply = f"echo {answer}; exit 0" if answer else "exit 1"
        script = (
            "#!/bin/sh\n"
            f'for a in "$@"; do [ "$a" = {path} ] && {{ {reply}; }}; done\n'
            f'exec {shutil.which(name)} "$@"\n'
        )
        (bin_dir / name).write_text(script, encoding="utf-8")
        (bin_dir / name).chmod(0o755)

    (bin_dir / "timedatectl").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    (bin_dir / "timedatectl").chmod(0o755)
    tool("head", "/etc/timezone", timezone_file)
    tool("readlink", "/etc/localtime", localtime)
    return bin_dir


@pytest.mark.parametrize(
    ("timezone_file", "localtime", "zone"),
    [
        ("Asia/Tokyo", "/usr/share/zoneinfo/America/New_York", "Asia/Tokyo"),
        (None, "/usr/share/zoneinfo/America/New_York", "America/New_York"),
    ],
    ids=["etc-timezone", "localtime-link"],
)
@pytest.mark.skipif(
    os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv"),
    reason="inside a container the installer reads no host zone by design",
)
def test_admin_installer_reads_the_host_zone_from_its_files(tmp_path, timezone_file, localtime, zone):
    work = tmp_path / "work"
    work.mkdir()

    result = _run_admin_installer(
        work, None, host=_host(tmp_path, timezone_file=timezone_file, localtime=localtime)
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert _admin_zone(work) == f'"{zone}"'


def test_admin_installer_on_a_host_without_a_zone_writes_none(tmp_path):
    work = tmp_path / "work"
    work.mkdir()

    result = _run_admin_installer(work, None, host=_host(tmp_path))

    assert result.returncode == 0, result.stdout + result.stderr
    assert "No time zone could be read here" in result.stderr
    assert _admin_zone(work) == '""'
    assert _env_admin_zones(work) == []


def test_admin_installer_on_a_host_without_a_zone_says_force_leaves_none(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    host = _host(tmp_path)
    assert _run_admin_installer(work, "Europe/Lisbon", host=host).returncode == 0
    (work / ".env.admin").unlink()

    result = _run_admin_installer(work, None, "--force", host=host)

    assert result.returncode == 0, result.stdout + result.stderr
    assert (
        "--force replaces EMS_TIMEZONE=Europe/Lisbon in docker-compose.admin.yml with no zone."
        in result.stderr
    )


def test_admin_installer_on_a_host_without_a_zone_removes_one_it_cannot_write(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    host = _host(tmp_path)
    assert _run_admin_installer(work, "Europe/Lisbon", host=host).returncode == 0
    (work / "docker-compose.admin.yml").unlink()
    env_admin = work / ".env.admin"
    env_admin.write_text(read(env_admin).replace("TZ=Europe/Lisbon", "TZ=:bad"), encoding="utf-8")

    result = _run_admin_installer(work, None, host=host)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "TZ=:bad in .env.admin is not a zone name this installer writes; it is removed." in result.stderr
    assert "Removed TZ from .env.admin: docker-compose.admin.yml records none." in result.stdout
    assert _env_admin_zones(work) == []


def test_admin_runtime_compose_files_pass_the_zone_on():
    """As EMS_TIMEZONE: a TZ in the Admin's environment would win every compose call.

    Without a zone they pass none: a UTC fallback written into an EMS .env
    looked like a zone someone chose.
    """

    for compose in (RUNTIME_COMPOSE, RUNTIME_BRIDGE, RUNTIME_DISCOVERY):
        text = read(compose)
        assert 'EMS_TIMEZONE: "${TZ:-}"' in text, compose.name
        assert "\n      TZ:" not in text, compose.name


def test_admin_installer_https_dry_run_mentions_browser_warning(tmp_path):
    # Dry-run degrades without Docker and still prints the HTTPS/self-signed note.
    result = subprocess.run(
        ["sh", str(INSTALLER), "--dry-run", "--https"],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "https://127.0.0.1:8091" in result.stdout
    assert "certificate warning" in result.stdout
    assert "8090/8091" in result.stdout


@pytest.mark.parametrize("flags", [[], ["--bridge"], ["--discovery-only"]])
def test_admin_installer_lets_docker_bring_the_admin_back_after_a_reboot(tmp_path, flags):
    # "no" left a rebooted host with EMS running and the Admin gone; an explicit
    # Stop still holds under unless-stopped.
    work = tmp_path / "work"
    work.mkdir()
    result = subprocess.run(
        ["sh", str(INSTALLER), "--no-start", "--install-dir", str(work), *flags],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    text = read(work / "docker-compose.admin.yml")
    assert f"    restart: {ADMIN_RESTART_POLICY}\n" in text
    assert 'restart: "no"' not in text
    # The appliance recognises the installer's own file by this line, and only
    # there treats `restart: "no"` as the installer's rather than an operator's.
    assert any(line.startswith(INSTALLER_MARKER) for line in text.splitlines())


def test_admin_runtime_compose_files_bring_the_admin_back_after_a_reboot():
    for compose in (RUNTIME_COMPOSE, RUNTIME_BRIDGE, RUNTIME_DISCOVERY):
        text = read(compose)
        assert f"    restart: {ADMIN_RESTART_POLICY}\n" in text, compose.name
        assert 'restart: "no"' not in text, compose.name


def test_admin_installer_dry_run_writes_nothing(tmp_path):
    # Dry-run degrades gracefully with or without Docker and must not touch disk.
    result = subprocess.run(
        ["sh", str(INSTALLER), "--dry-run"],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "DRY-RUN" in result.stdout
    assert not (tmp_path / "docker-compose.admin.yml").exists()
    assert not (tmp_path / "config").exists()


def test_admin_installer_dry_run_plans_for_the_named_install_dir(tmp_path):
    target = tmp_path / "planned"
    result = subprocess.run(
        ["sh", str(INSTALLER), "--dry-run", "--install-dir", str(target)],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"Install dir:   {target}\n" in result.stdout
    assert f"{target}/data/admin" in result.stdout
    assert not target.exists()


def test_admin_installer_dry_run_checks_existing_files_in_the_install_dir(tmp_path):
    (tmp_path / "docker-compose.admin.yml").write_text("services: {}\n")
    target = tmp_path / "planned"
    result = subprocess.run(
        ["sh", str(INSTALLER), "--dry-run", "--install-dir", str(target)],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "DRY-RUN: write docker-compose.admin.yml" in result.stdout
    assert "Keeping existing" not in result.stdout


def test_admin_installer_dry_run_ok_with_root_ids(tmp_path):
    # Root/zero ids must not fail --dry-run (it writes nothing anyway).
    env = dict(os.environ, PUID="0", PGID="0")
    result = subprocess.run(
        ["sh", str(INSTALLER), "--dry-run"],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (tmp_path / "docker-compose.admin.yml").exists()


def test_admin_installer_no_start_ok_with_root_ids(tmp_path):
    # --no-start writes config even with root ids (warns, does not fail); this is
    # what lets a root/no-Docker CI sandbox exercise config generation.
    work = tmp_path / "work"
    work.mkdir()
    env = dict(os.environ, PUID="0", PGID="0")
    result = subprocess.run(
        ["sh", str(INSTALLER), "--no-start", "--install-dir", str(work)],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (work / "docker-compose.admin.yml").is_file()


def test_admin_installer_real_install_still_refuses_root(tmp_path):
    # A real install (START=1) must still refuse to proceed with root ids.
    work = tmp_path / "work"
    work.mkdir()
    env = dict(os.environ, PUID="0", PGID="0")
    result = subprocess.run(
        ["sh", str(INSTALLER), "--install-dir", str(work)],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode != 0
    assert not (work / "docker-compose.admin.yml").exists()


# --- Runtime Compose contract ---------------------------------------------


def test_admin_runtime_compose_uses_published_image_without_build():
    text = read(RUNTIME_COMPOSE)
    assert ADMIN_IMAGE in text
    assert "build:" not in text
    assert "/var/run/docker.sock:/var/run/docker.sock" in text
    assert '"${EMS_INSTALL_DIR}:${EMS_INSTALL_DIR}"' in text
    assert '"${EMS_ADMIN_DATA_DIR}:${EMS_ADMIN_DATA_DIR}"' in text
    # Hardened runtime settings carry over from the source compose.
    assert "read_only: true" in text
    assert "no-new-privileges:true" in text
    assert "${DOCKER_GID" in text
    # The end-user default is host networking, so no Docker port mapping.
    assert "network_mode: host" in text
    assert "ports:" not in text


def test_admin_runtime_bridge_compose_publishes_loopback_port():
    text = read(RUNTIME_BRIDGE)
    assert ADMIN_IMAGE in text
    assert "build:" not in text
    # Bridge mode publishes a port (loopback by default) instead of host net.
    assert "network_mode: host" not in text
    assert "ports:" in text
    assert '"${EMS_ADMIN_BIND:-127.0.0.1}:${EMS_ADMIN_PORT:-8090}:8090"' in text
    # Still deployment-capable and same-path mounted like the host-net default.
    assert "/var/run/docker.sock:/var/run/docker.sock" in text
    assert "${DOCKER_GID" in text
    assert '"${EMS_INSTALL_DIR}:${EMS_INSTALL_DIR}"' in text
    assert '"${EMS_ADMIN_DATA_DIR}:${EMS_ADMIN_DATA_DIR}"' in text


def test_admin_runtime_compose_files_declare_optional_https_env():
    for compose in (RUNTIME_COMPOSE, RUNTIME_BRIDGE):
        text = read(compose)
        # HTTPS is opt-in and defaults to off; HTTP is never disabled.
        assert 'EMS_ADMIN_HTTPS_ENABLED: "${EMS_ADMIN_HTTPS_ENABLED:-false}"' in text
        assert 'EMS_ADMIN_HTTPS_PORT: "${EMS_ADMIN_HTTPS_PORT:-8091}"' in text
        assert "EMS_ADMIN_HTTPS_AUTO_GENERATE" in text


def test_admin_installer_still_installs_the_rolling_build_when_asked(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    result = subprocess.run(
        ["sh", str(INSTALLER), "--no-start", "--install-dir", str(work), "--tag", "latest"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    text = read(work / "docker-compose.admin.yml")
    assert f"image: {ADMIN_IMAGE}:latest" in text
    assert 'EMS_ADMIN_TAG: "latest"' in text
    assert "EMS_ADMIN_TAG=latest\n" in read(work / ".env.admin")


def test_admin_runtime_discovery_only_compose_defaults_to_the_newest_release():
    assert f"image: {ADMIN_IMAGE}:${{EMS_ADMIN_TAG:-stable}}" in read(RUNTIME_DISCOVERY)


def test_admin_runtime_compose_files_declare_admin_update_metadata():
    for compose in (RUNTIME_COMPOSE, RUNTIME_BRIDGE):
        text = read(compose)
        # Stable container name + non-secret identity for the self-update flow.
        assert "container_name: ${EMS_ADMIN_CONTAINER_NAME:-ems-solarflow-admin}" in text
        assert "EMS_ADMIN_IMAGE:" in text
        assert f"image: {ADMIN_IMAGE}:${{EMS_ADMIN_TAG:-stable}}" in text
        assert 'EMS_ADMIN_TAG: "${EMS_ADMIN_TAG:-stable}"' in text
        assert "EMS_ADMIN_COMPOSE_FILE:" in text
        assert "EMS_ADMIN_COMPOSE_SERVICE:" in text
        assert "EMS_ADMIN_CONTAINER_NAME:" in text


def test_admin_runtime_bridge_compose_maps_optional_https_port():
    text = read(RUNTIME_BRIDGE)
    assert (
        '"${EMS_ADMIN_HTTPS_BIND:-127.0.0.1}:${EMS_ADMIN_HTTPS_PORT:-8091}:8091"'
        in text
    )


def test_admin_runtime_discovery_only_has_no_socket_or_build():
    text = read(RUNTIME_DISCOVERY)
    assert ADMIN_IMAGE in text
    assert "build:" not in text
    assert "docker.sock" not in text
    assert "DOCKER_GID" not in text
    # Discovery-only also defaults to host networking so scans see the LAN.
    assert "network_mode: host" in text
    assert "ports:" not in text
    # Same-path mounting is preserved even without the socket.
    assert '"${EMS_INSTALL_DIR}:${EMS_INSTALL_DIR}"' in text
    assert '"${EMS_ADMIN_DATA_DIR}:${EMS_ADMIN_DATA_DIR}"' in text


# --- Docker publish workflow contract -------------------------------------


def test_publish_workflow_builds_both_images():
    text = read(PUBLISH_WORKFLOW)
    # The existing EMS image publish stays in place...
    assert "ghcr.io/basecubedev/ems-solarflow-api-control" in text
    # ...alongside the new Admin Console image from the Admin Dockerfile.
    assert ADMIN_IMAGE in text
    assert "deploy/admin/Dockerfile" in text
    # Admin image follows the same tag rules as the EMS image.
    assert "type=ref,event=tag" in text
    assert (
        "type=raw,value=latest,enable=${{ github.ref == 'refs/heads/main' }}" in text
    )


# --- Gated: generate and validate Compose with a real daemon --------------


docker_required = pytest.mark.skipif(
    not docker_compose_ready(), reason="docker daemon not available"
)


@docker_required
@pytest.mark.parametrize("mode", ["deployment", "discovery-only"])
def test_installer_generates_valid_compose(tmp_path, mode):
    work = tmp_path / "work"
    work.mkdir()
    args = ["sh", str(INSTALLER), "--no-start"]
    if mode == "discovery-only":
        args.append("--discovery-only")
    result = subprocess.run(args, cwd=str(work), capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr

    compose = work / "docker-compose.admin.yml"
    assert compose.is_file()
    text = read(compose)
    assert ADMIN_IMAGE in text
    assert "build:" not in text
    for sub in ("releases", "state", "staging", "backups"):
        assert (work / "data" / "admin" / sub).is_dir(), sub

    if mode == "deployment":
        assert "/var/run/docker.sock:/var/run/docker.sock" in text
    else:
        assert "docker.sock" not in text

    validated = subprocess.run(
        ["docker", "compose", "-f", str(compose), "config"],
        capture_output=True,
        text=True,
    )
    assert validated.returncode == 0, validated.stderr


@docker_required
def test_installer_default_generates_host_network_compose(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    result = subprocess.run(
        ["sh", str(INSTALLER), "--no-start"],
        cwd=str(work),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    compose = work / "docker-compose.admin.yml"
    text = read(compose)
    assert "network_mode: host" in text
    assert "127.0.0.1:8090:8090" not in text
    validated = subprocess.run(
        ["docker", "compose", "-f", str(compose), "config"],
        capture_output=True,
        text=True,
    )
    assert validated.returncode == 0, validated.stderr


@docker_required
def test_installer_host_https_enables_env_without_port_mapping(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    result = subprocess.run(
        ["sh", str(INSTALLER), "--no-start", "--https"],
        cwd=str(work),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    text = read(work / "docker-compose.admin.yml")
    assert 'EMS_ADMIN_HTTPS_ENABLED: "true"' in text
    # Host networking never adds a Docker port mapping, even with HTTPS.
    assert "network_mode: host" in text
    assert "ports:" not in text
    validated = subprocess.run(
        ["docker", "compose", "-f", str(work / "docker-compose.admin.yml"), "config"],
        capture_output=True,
        text=True,
    )
    assert validated.returncode == 0, validated.stderr


@docker_required
def test_installer_bridge_https_maps_8091(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    result = subprocess.run(
        ["sh", str(INSTALLER), "--no-start", "--bridge", "--https"],
        cwd=str(work),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    text = read(work / "docker-compose.admin.yml")
    assert 'EMS_ADMIN_HTTPS_ENABLED: "true"' in text
    assert "127.0.0.1:8091:8091" in text
    validated = subprocess.run(
        ["docker", "compose", "-f", str(work / "docker-compose.admin.yml"), "config"],
        capture_output=True,
        text=True,
    )
    assert validated.returncode == 0, validated.stderr


@docker_required
def test_installer_default_omits_https_port_mapping(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    result = subprocess.run(
        ["sh", str(INSTALLER), "--no-start", "--bridge"],
        cwd=str(work),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    text = read(work / "docker-compose.admin.yml")
    assert 'EMS_ADMIN_HTTPS_ENABLED: "false"' in text
    # Without --https the bridge compose maps only the HTTP port.
    assert "8091:8091" not in text


@docker_required
def test_installer_bridge_publishes_loopback_port(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    result = subprocess.run(
        ["sh", str(INSTALLER), "--no-start", "--bridge"],
        cwd=str(work),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    compose = work / "docker-compose.admin.yml"
    text = read(compose)
    assert "network_mode: host" not in text
    assert "127.0.0.1:8090:8090" in text
    validated = subprocess.run(
        ["docker", "compose", "-f", str(compose), "config"],
        capture_output=True,
        text=True,
    )
    assert validated.returncode == 0, validated.stderr


def test_smoke_marker():
    assert sys.executable


def test_admin_installer_warns_of_an_install_dir_too_deep_for_the_ems_socket(tmp_path):
    deep = "/opt/" + "x" * 90
    result = subprocess.run(
        ["sh", str(INSTALLER), "--dry-run", "--install-dir", deep],
        capture_output=True, text=True,
    )

    assert result.returncode == 0
    assert "warning: the install directory is too long" in result.stderr
    assert "cannot reach the EMS" in result.stderr

    short = subprocess.run(
        ["sh", str(INSTALLER), "--dry-run", "--install-dir", "/opt/ems-solarflow"],
        capture_output=True, text=True,
    )
    assert "install directory is too long" not in short.stderr

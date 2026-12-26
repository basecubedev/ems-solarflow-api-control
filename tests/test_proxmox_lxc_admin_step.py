# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Proxmox VE script's Admin Console step, run for real in a Debian container.

deploy/proxmox/ems-solarflow-lxc.sh runs this step in the new container as
root; the Admin Console installer refuses root for a real start. Here the
step's own script runs in debian:12 and debian:13 as root with the real
deploy/admin/install-admin-console.sh, a ``curl`` that hands it over from the
checkout and a ``docker`` that answers as an engine with Compose would, and
the test holds the installer to having run as the service user and written
its files as that user.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from docker_e2e_utils import docker_compose_ready

pytestmark = [
    pytest.mark.integration,
    pytest.mark.docker,
    pytest.mark.setup,
    pytest.mark.skipif(not hasattr(os, "getuid"), reason="POSIX-only Docker test"),
    pytest.mark.skipif(not docker_compose_ready(), reason="Docker is not available"),
]

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "deploy" / "proxmox" / "ems-solarflow-lxc.sh"
INSTALLER = ROOT / "deploy" / "admin" / "install-admin-console.sh"

FAKE_DOCKER = """#!/bin/sh
case "$*" in
    "compose version --short") echo 2.30.0 ;;
    "compose version") echo "Docker Compose version v2.30.0" ;;
    info*) [ "$(id -u)" -eq 0 ] || id -nG | grep -qw docker ;;
    *) exit 0 ;;
esac
"""

FAKE_CURL = """#!/bin/sh
for last; do :; done
cp /src/install-admin-console.sh "./${last##*/}"
"""

CHECK = """
set -euo pipefail
groupadd --system docker
install -m 0755 /src/fake-docker /usr/local/bin/docker
install -m 0755 /src/fake-curl /usr/local/bin/curl
bash -c "$(cat /src/admin-step.sh)" bash ems /opt/ems-solarflow-api-control https://example.invalid/deploy/admin/install-admin-console.sh
id -u ems
stat -c '%U' /opt/ems-solarflow-api-control /opt/ems-solarflow-api-control/docker-compose.admin.yml
grep -E '^(PUID|PGID)=' /opt/ems-solarflow-api-control/.env.admin
"""


def admin_step():
    text = SCRIPT.read_text(encoding="utf-8")
    match = re.search(r"^ADMIN_INSTALL=\$\(cat <<'SCRIPT'\n(.*?)\nSCRIPT\n\)$", text, flags=re.S | re.M)
    assert match, "the script keeps its Admin Console step in ADMIN_INSTALL"
    return match.group(1) + "\n"


@pytest.mark.parametrize("image", ["debian:12", "debian:13"])
def test_the_admin_console_step_runs_the_real_installer_as_the_service_user(tmp_path, image):
    src = tmp_path / "src"
    src.mkdir()
    (src / "admin-step.sh").write_text(admin_step(), encoding="utf-8")
    (src / "fake-docker").write_text(FAKE_DOCKER, encoding="utf-8")
    (src / "fake-curl").write_text(FAKE_CURL, encoding="utf-8")
    shutil.copy(INSTALLER, src / "install-admin-console.sh")
    os.chmod(src, 0o755)
    for path in src.iterdir():
        os.chmod(path, 0o644)
    result = subprocess.run(
        ["docker", "run", "--rm", "-v", f"{src}:/src:ro", image, "bash", "-c", CHECK],
        capture_output=True, text=True, timeout=600,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    lines = result.stdout.strip().splitlines()
    uid = lines[-5]
    assert uid.isdigit() and int(uid) >= 1000, result.stdout
    assert lines[-4:-2] == ["ems", "ems"], result.stdout
    assert lines[-2:] == [f"PUID={uid}", f"PGID={uid}"], result.stdout
    assert "needs a non-root numeric user" not in result.stderr

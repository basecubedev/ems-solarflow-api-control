# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The host's time zone, read through Docker and left for the EMS in its data directory.

A container sees the host's zone only where its Compose file passes ``TZ``;
an installation whose ``.env`` or Compose file predates that runs on UTC.
The Admin console reaches the host's Docker anyway, so as it starts it reads
the host's ``/etc/timezone``, else where ``/etc/localtime`` links, in a
throwaway container of its own image with ``/etc`` mounted read-only and no
network, and leaves the zone in ``data/host-timezone``
(``ems.time_zone.HOST_ZONE_FILENAME``). The EMS takes it at its next start
where ``system.timezone`` names none. Nothing here raises into the Admin.
"""

import subprocess

from ems.file_io import atomic_write_bytes
from ems.time_zone import host_zone_from, host_zone_path, read_host_zone

READ_TIMEOUT_SECONDS = 60
_SEPARATOR = "\n--ems-localtime--\n"


def host_zone_command(image):
    """The ``docker run`` that prints the host's ``/etc/timezone`` and where its ``/etc/localtime`` links."""

    if not isinstance(image, str) or not image or image.startswith("-"):
        raise ValueError("no image reference to run")
    return [
        "docker",
        "run",
        "--rm",
        "--pull",
        "never",
        "--network",
        "none",
        "--user",
        "65534:65534",
        "--entrypoint",
        "sh",
        "--mount",
        "type=bind,src=/etc,dst=/host-etc,readonly",
        image,
        "-c",
        "cat /host-etc/timezone 2>/dev/null; printf '\\n--ems-localtime--\\n'; readlink /host-etc/localtime 2>/dev/null; true",
    ]


def read_host_zone_through_docker(image, run=subprocess.run):
    """The host's zone name, or ``None`` where Docker or the host cannot say."""

    try:
        result = run(host_zone_command(image), capture_output=True, text=True, timeout=READ_TIMEOUT_SECONDS, check=False)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if result.returncode != 0 or _SEPARATOR not in (result.stdout or ""):
        return None
    timezone_file, link = result.stdout.split(_SEPARATOR, 1)
    return host_zone_from(timezone_file, link)


def record_host_zone(data_dir, zone):
    """Leave ``zone`` in ``data_dir`` for the EMS; True where the file changed. A zone of ``None`` leaves the file as it is."""

    if zone is None or read_host_zone(data_dir) == zone:
        return False
    atomic_write_bytes(host_zone_path(data_dir), f"{zone}\n".encode())
    return True


def record_from_docker(data_dir, image, run=subprocess.run):
    """Read the host's zone and leave it for the EMS; the zone recorded, or ``None``. Never raises."""

    try:
        zone = read_host_zone_through_docker(image, run=run)
        if zone is not None and data_dir.is_dir():
            record_host_zone(data_dir, zone)
        return zone
    except Exception:
        return None

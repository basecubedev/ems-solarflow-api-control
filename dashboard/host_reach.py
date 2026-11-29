# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Whether this process runs in a Docker bridge network rather than on the host's.

The Admin console names its ports to the EMS (``dashboard.console_address``)
only while they are the host's. A process in a container that sees none of
the host's Docker interfaces runs in a network of its own; one on the host's
network of a Docker host always sees them. Import-side-effect-free, so the
Admin image can carry it.
"""

import os

NET_CLASS = "/sys/class/net"
CONTAINER_MARK = "/.dockerenv"


def in_bridge_network(net_class=NET_CLASS, mark=CONTAINER_MARK):
    """Whether this process runs in a Docker container on a network of its own, not the host's."""

    if not os.path.exists(mark):
        return False
    try:
        names = os.listdir(net_class)
    except OSError:
        return False
    return not any(name == "docker0" or name.startswith(("br-", "veth")) for name in names)

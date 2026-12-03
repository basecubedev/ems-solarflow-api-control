# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draw the QR code of the community chat for the About page and the documentation.

The address is ``COMMUNITY_CHAT`` in ``frontend/shared/lib/about.js``. The
code is drawn once, at error correction level M, by ``qrencode`` (the
``qrencode`` package of Debian and Ubuntu), and committed as a plain SVG, so no
browser and no build needs a QR library. Run this again only when the address
changes; ``tests/test_community_chat.py`` reads the committed images back and
checks that they lead to the address.
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ABOUT = ROOT / "frontend" / "shared" / "lib" / "about.js"
OUTPUTS = (
    ROOT / "frontend" / "shared" / "brand" / "community-chat-qr.svg",
    ROOT / "docs" / "assets" / "community-chat-qr.svg",
)
QUIET_ZONE = 4
HEADER = "<!-- SPDX-FileCopyrightText: 2026 basecubedev -->\n<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->\n"


def community_chat_address(about_text):
    """The ``COMMUNITY_CHAT`` address that ``about.js`` exports."""

    match = re.search(r'^export const COMMUNITY_CHAT = "([^"]+)";$', about_text, re.MULTILINE)
    if match is None:
        raise ValueError("about.js exports no COMMUNITY_CHAT address")
    return match.group(1)


def qr_modules(address, run=subprocess.run):
    """The QR code of ``address`` as rows of booleans (dark is True), drawn by ``qrencode``."""

    result = run(["qrencode", "-t", "ASCII", "-l", "M", "-m", "0", address], capture_output=True, text=True, check=True)
    rows = [line for line in result.stdout.splitlines() if line]
    return [[line[index] == "#" for index in range(0, len(line), 2)] for line in rows]


def svg(modules):
    """A square SVG of ``modules`` with a light quiet zone, one stroked path of dark runs a module high."""

    size = len(modules) + 2 * QUIET_ZONE
    runs = []
    for y, row in enumerate(modules):
        x = 0
        while x < len(row):
            if row[x]:
                start = x
                while x < len(row) and row[x]:
                    x += 1
                runs.append(f"M{start + QUIET_ZONE} {y + QUIET_ZONE}.5h{x - start}")
            else:
                x += 1
    return (
        f"{HEADER}"
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" shape-rendering="crispEdges">'
        f'<rect width="{size}" height="{size}" fill="#fff"/>'
        f'<path stroke="#000" d="{"".join(runs)}"/></svg>\n'
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.parse_args(argv)
    image = svg(qr_modules(community_chat_address(ABOUT.read_text(encoding="utf-8"))))
    for output in OUTPUTS:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(image, encoding="utf-8")
        print(output.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())

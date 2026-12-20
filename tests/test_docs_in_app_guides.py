# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The app's links into the user guide land on a page and a heading that exist.

``frontend/shared/lib/guides.js`` names, for every page of the three apps and
for the cards and settings features that carry a guide, a page of ``docs/`` and
where meant the anchor of one of its headings. The links point at the published
site, so a page left out of the site's navigation, a renamed heading or a moved
page would answer 404 or open at the top without a test failing anywhere else.
The frontend's own test (``frontend/shared/tests/guides.test.js``) pairs the
topics with the pages and components that name them.
"""
import re
import tomllib
from pathlib import Path

import pytest

from tests.test_docs_local_links import _heading_anchors

pytestmark = [
    pytest.mark.contract,
    pytest.mark.documentation,
]

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
GUIDES = ROOT / "frontend" / "shared" / "lib" / "guides.js"
ABOUT = ROOT / "frontend" / "shared" / "lib" / "about.js"
_ENTRY = re.compile(r'^\s+"?([\w.]+)"?: "([^"]+)",$', re.MULTILINE)


def _guides():
    body = GUIDES.read_text(encoding="utf-8").split("Object.freeze({", 1)[1].split("});", 1)[0]
    return dict(_ENTRY.findall(body))


def _nav_pages(entries):
    for entry in entries:
        if isinstance(entry, str):
            yield entry
            continue
        for value in entry.values():
            yield from _nav_pages(value) if isinstance(value, list) else [value]


def _site():
    return tomllib.loads((ROOT / "zensical.toml").read_text(encoding="utf-8"))["project"]


GUIDE_ENTRIES = sorted(_guides().items())


def test_the_registry_is_read_whole():
    body = GUIDES.read_text(encoding="utf-8").split("Object.freeze({", 1)[1].split("});", 1)[0]
    lines = [line for line in body.splitlines() if line.strip()]

    assert len(GUIDE_ENTRIES) == len(lines) >= 40


def test_the_links_point_at_the_published_site():
    site = re.search(r'export const DOCS_SITE = "([^"]+)";', ABOUT.read_text(encoding="utf-8")).group(1)

    assert f"{site}/" == _site()["site_url"]


@pytest.mark.parametrize(("topic", "target"), GUIDE_ENTRIES, ids=[topic for topic, _ in GUIDE_ENTRIES])
def test_every_guide_is_a_published_page_and_heading(topic, target):
    page, _, anchor = target.partition("#")
    path = DOCS / page

    assert path.is_file(), f"{topic}: {page} is no page of docs/"
    assert not path.read_text(encoding="utf-8").startswith("# Moved\n"), f"{topic}: {page} only says where its content moved"
    assert page in set(_nav_pages(_site()["nav"])), f"{topic}: {page} is not in the site's navigation"
    if anchor:
        assert anchor in _heading_anchors(path), f"{topic}: {page} has no heading #{anchor}"
        assert not re.search(r"-\d+$", anchor), f"{topic}: #{anchor} is a repeated heading, which the site anchors differently"

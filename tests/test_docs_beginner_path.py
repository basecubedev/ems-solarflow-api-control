# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The one way in for a new user: every entry point names ``docs/user/first-day.md``
first, and the glossary it leads to stays a glossary, one entry per word in
alphabetical order. See docs/user/first-day.md and docs/user/glossary.md.
"""
import re
import tomllib
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.contract,
    pytest.mark.documentation,
]

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
FIRST_DAY = DOCS / "user" / "first-day.md"
GLOSSARY = DOCS / "user" / "glossary.md"


def read(path):
    return path.read_text(encoding="utf-8")


def _entries():
    return re.findall(r"^## (.+)$", read(GLOSSARY), flags=re.MULTILINE)


def test_the_readme_sends_a_new_user_to_the_first_day_page():
    tip = next(line for line in read(ROOT / "README.md").splitlines() if "New to EMS SolarFlow?" in line)

    assert "docs/user/first-day.md" in tip


def test_the_readme_says_what_you_need_and_how_to_start_before_the_hardware_table():
    headings = re.findall(r"^## (.+)$", read(ROOT / "README.md"), flags=re.MULTILINE)

    assert headings.index("Hardware requirements") < headings.index("Get started") < headings.index("Supported hardware at a glance")


def test_the_readme_links_what_the_appliance_claim_means():
    text = read(ROOT / "README.md")
    claim = text[text.index("partly confirmed on physical hardware"):].split("\n\n", 1)[0]

    assert "docs/user/appliance/index.md#what-not-confirmed-means" in claim


def _demo_url():
    site = tomllib.loads(read(ROOT / "zensical.toml"))["project"]["site_url"]
    return f"{site}dashboard-demo/"


@pytest.mark.parametrize("page", ["README.md", "docs/user/first-day.md", "docs/user/index.md", "docs/user/dashboard/index.md", "docs/README.md"])
def test_the_ways_in_offer_the_demo_and_say_the_admin_console_is_not_in_it(page):
    text = " ".join(read(ROOT / page).split())
    at = text.index(f"]({_demo_url()})")
    around = text[max(0, at - 300):at + 300]

    assert "Admin Console" in around


def test_the_user_index_names_the_first_day_page_first():
    start = read(DOCS / "user" / "index.md").split("## Start here", 1)[1].split("\n## ", 1)[0]
    rows = [line for line in start.splitlines() if line.startswith("| **")]

    assert "(first-day.md)" in rows[0]


def test_the_site_lists_the_first_day_page_right_after_the_user_index():
    guide = next(entry["User guide"] for entry in tomllib.loads(read(ROOT / "zensical.toml"))["project"]["nav"] if "User guide" in entry)

    assert guide[:2] == ["user/index.md", {"Your first day": "user/first-day.md"}]


@pytest.mark.parametrize("page", ["quickstart.md", "first-run-checklist.md", "user/admin/guided-setup.md", "user/admin-setup.md"])
def test_the_other_ways_in_point_a_browser_user_to_the_first_day_page(page):
    assert "first-day.md" in read(DOCS / page)


def test_the_first_day_page_leads_to_the_glossary():
    assert "(glossary.md)" in read(FIRST_DAY)


def test_the_glossary_lists_each_word_once_in_alphabetical_order():
    entries = _entries()

    assert len(entries) >= 30
    assert len(entries) == len(set(entries))
    assert entries == sorted(entries, key=str.casefold)

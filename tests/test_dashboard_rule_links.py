# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Overview's rule rows lead to where each rule is changed: the Admin console's settings address names a tab and a section it has."""

from pathlib import Path

import pytest

from ems.config_catalog import get_config_feature_sections
from tests.modern_frontend import js_export

pytestmark = [pytest.mark.unit, pytest.mark.admin]

ROOT = Path(__file__).resolve().parents[1]
STATUS_JS = ROOT / "frontend" / "dashboard-modern" / "src" / "lib" / "status.js"
SETTINGS_SVELTE = ROOT / "frontend" / "admin-modern" / "src" / "pages" / "Settings.svelte"


def test_every_settings_address_of_a_rule_is_a_tab_and_section_the_console_has():
    rules = js_export(STATUS_JS, "RULES")
    if rules is None:
        pytest.skip("Node is required to read the dashboard's rules")
    sections = {
        section["id"]: ("expert" if section.get("setup_group") == "advanced" else "features")
        for section in get_config_feature_sections(mode="maintenance")
    }
    tabs = SETTINGS_SVELTE.read_text(encoding="utf-8")

    addresses = [rule["settings"] for rule in rules if rule.get("settings")]
    assert addresses
    for address in addresses:
        tab, _, section = address.partition("/")
        assert f'"{tab}"' in tabs, address
        if section:
            assert sections.get(section) == tab, address

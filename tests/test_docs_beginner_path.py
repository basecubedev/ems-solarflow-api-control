# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The glossary stays a glossary: one entry per word, in alphabetical order.
See docs/user/glossary.md.
"""
import re
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.contract,
    pytest.mark.documentation,
]

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
GLOSSARY = DOCS / "user" / "glossary.md"


def read(path):
    return path.read_text(encoding="utf-8")


def _entries():
    return re.findall(r"^## (.+)$", read(GLOSSARY), flags=re.MULTILINE)


def test_the_glossary_lists_each_word_once_in_alphabetical_order():
    entries = _entries()

    assert len(entries) >= 30
    assert len(entries) == len(set(entries))
    assert entries == sorted(entries, key=str.casefold)

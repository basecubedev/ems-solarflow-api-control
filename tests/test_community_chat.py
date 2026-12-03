# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The community chat on Matrix: one address, a QR code that leads to it, and every place that names it.

``COMMUNITY_CHAT`` in ``frontend/shared/lib/about.js`` is the address. The QR
code ``tools/build_community_chat_qr.py`` drew is read back module by module
(``qr_reader``), so a code that leads anywhere else, or that a phone would have
to correct, fails here. The README, the documentation and GitHub's issue
chooser name the same room.
"""

import importlib.util
import re
from pathlib import Path

import pytest
import yaml
from qr_reader import QrReadError, read, svg_modules

pytestmark = [
    pytest.mark.contract,
]

ROOT = Path(__file__).resolve().parents[1]
ABOUT = ROOT / "frontend" / "shared" / "lib" / "about.js"
IMAGES = (
    ROOT / "frontend" / "shared" / "brand" / "community-chat-qr.svg",
    ROOT / "docs" / "assets" / "community-chat-qr.svg",
)
GUIDE = ROOT / "docs" / "user" / "community-chat.md"
ROOM = "#ems-solarflow-api-control:matrix.org"


def _constant(name):
    match = re.search(rf'^export const {name} = "([^"]+)";$', ABOUT.read_text(encoding="utf-8"), re.MULTILINE)
    assert match, name
    return match.group(1)


def _tool():
    spec = importlib.util.spec_from_file_location("build_community_chat_qr", ROOT / "tools" / "build_community_chat_qr.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("image", IMAGES, ids=lambda path: path.relative_to(ROOT).as_posix())
def test_the_qr_code_leads_to_the_chat(image):
    text, level = read(svg_modules(image.read_text(encoding="utf-8")))

    assert text == _constant("COMMUNITY_CHAT")
    assert level == "M"


def test_both_images_are_the_one_the_tool_draws():
    committed = IMAGES[0].read_text(encoding="utf-8")
    tool = _tool()

    assert IMAGES[1].read_text(encoding="utf-8") == committed
    assert tool.svg(svg_modules(committed)) == committed
    assert tool.community_chat_address(ABOUT.read_text(encoding="utf-8")) == _constant("COMMUNITY_CHAT")
    assert {path.relative_to(ROOT) for path in tool.OUTPUTS} == {path.relative_to(ROOT) for path in IMAGES}


def test_a_code_with_any_one_wrong_module_is_not_read():
    modules = svg_modules(IMAGES[0].read_text(encoding="utf-8"))
    read_anyway = []
    for y, row in enumerate(modules):
        for x in range(len(row)):
            row[x] = not row[x]
            try:
                read(modules)
                read_anyway.append((x, y))
            except QrReadError:
                pass
            row[x] = not row[x]

    assert read_anyway == []


def test_the_tool_reads_qrencode_text_art_into_modules():
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return type("Result", (), {"stdout": "##  ##\n  ##  \n\n"})()

    assert _tool().qr_modules("https://example.org", run=run) == [[True, False, True], [False, True, False]]
    assert calls == [(["qrencode", "-t", "ASCII", "-l", "M", "-m", "0", "https://example.org"], {"capture_output": True, "text": True, "check": True})]


def test_both_links_name_the_one_room():
    assert _constant("COMMUNITY_CHAT") == f"https://matrix.to/#/{ROOM}"
    assert _constant("COMMUNITY_CHAT_ELEMENT") == f"https://app.element.io/#/room/{ROOM}"


def test_the_guide_the_about_page_links_is_the_published_page():
    about = ABOUT.read_text(encoding="utf-8")

    assert "export const COMMUNITY_CHAT_GUIDE = `${DOCS_SITE}/user/community-chat.html`;" in about
    assert '{ "Community chat" = "user/community-chat.md" }' in (ROOT / "zensical.toml").read_text(encoding="utf-8")


def test_the_guide_names_the_room_both_links_and_the_code():
    guide = GUIDE.read_text(encoding="utf-8")

    for text in (_constant("COMMUNITY_CHAT"), _constant("COMMUNITY_CHAT_ELEMENT"), f"`{ROOM}`", '<img src="../assets/community-chat-qr.svg"'):
        assert text in guide


def test_the_readme_the_documentation_home_and_the_user_index_lead_to_the_chat():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    documentation_home = (ROOT / "docs" / "README.md").read_text(encoding="utf-8")

    assert f"]({_constant('COMMUNITY_CHAT')})" in readme
    assert "[Community chat on Matrix](docs/user/community-chat.md)" in readme
    assert "[community chat on Matrix](user/community-chat.md)" in "\n".join(documentation_home.splitlines()[:8])
    assert "[Community chat on Matrix](community-chat.md)" in (ROOT / "docs" / "user" / "index.md").read_text(encoding="utf-8")


def test_the_issue_chooser_offers_the_chat():
    config = yaml.safe_load((ROOT / ".github" / "ISSUE_TEMPLATE" / "config.yml").read_text(encoding="utf-8"))

    assert config["blank_issues_enabled"] is True
    chat, discussions = config["contact_links"]
    assert (chat["name"], chat["url"]) == ("Community chat on Matrix", _constant("COMMUNITY_CHAT"))
    assert (discussions["name"], discussions["url"]) == ("Discussions", "https://github.com/basecubedev/ems-solarflow-api-control/discussions")
    assert all(link["about"] for link in (chat, discussions))

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Guard the audience-split documentation structure.

These tests protect the split between user, technical and developer docs, the
compact-router shape of the root README, the Admin Console user-facing naming,
FAQ coverage, and the preservation of technical knowledge after the move. They
check for headings/links and short copy snippets, not exact long paragraphs.
"""
from html.parser import HTMLParser
from pathlib import Path

import pytest

from tests.test_docs_local_links import _EXTERNAL, _heading_anchors

pytestmark = [
    pytest.mark.contract,
    pytest.mark.documentation,
]

ROOT = Path(__file__).resolve().parents[1]

# One ceiling for the root README, asserted from three directions below. Three
# separate literals had already drifted apart (110, 110, 130), which means the
# loosest one was the only rule actually in force.
README_MAX_LINES = 174


def read(path):
    return path.read_text(encoding="utf-8")


# --- Shared Admin/Dashboard password ---------------------------------------


def test_user_docs_document_shared_admin_dashboard_password():
    text = read(ROOT / "docs" / "user" / "admin-console.md")
    assert "same password as the EMS Dashboard" in text
    assert "config/dashboard-auth.json" in text
    assert "first" in text.lower()


def test_readme_mentions_first_start_password_without_becoming_security_manual():
    text = read(ROOT / "README.md")
    assert "shared EMS/Admin password" in text or "Admin Console password" in text
    assert len(text.splitlines()) <= README_MAX_LINES


# --- README is a compact router, not a manual -----------------------------


def test_readme_is_router_not_manual():
    text = read(ROOT / "README.md")
    assert "install-admin-console.sh" in text
    # Docker Bootstrap and Developer Setup are links only in the README.
    assert "install-docker.sh" not in text
    assert "git clone" not in text
    assert "docker compose exec ems python3 emsctl.py diagnose" not in text
    assert '"dry_run"' not in text


def test_readme_is_router_sized():
    # Router target: short. 150 lines is the hard ceiling (top-of-file status
    # badges included). It was 110 until the host sizing table landed, and 130
    # until Get started split into the two ways in -- a dedicated Raspberry Pi
    # or a machine you already run. Which of the two you are is the first
    # question, and answering it is routing; at 130 the split only fitted by
    # compressing prose until it read like a telegram. It became 160 when the
    # install section started naming Docker and saying how to tell the install
    # worked: the one prerequisite that makes the script fail, and the one page
    # that proves it did not, are routing too -- a reader who does not have
    # Docker is routed to a copy/paste command that cannot work. It became 161
    # when external devices read over MQTT got their row in the hardware
    # summary: which hardware fits at all is the reader's first routing question.
    # It became 164 when the README said who stands behind the software: that
    # Zendure does not, and that help comes from this project's issues, routes a
    # reader before they install anything. It became 174 when Get started gained
    # the Proxmox VE server as a third way in, with its one command: a reader
    # who runs Proxmox VE is routed there before the Docker install.
    lines = read(ROOT / "README.md").splitlines()
    assert len(lines) <= README_MAX_LINES, len(lines)


def test_readme_routes_to_three_setup_paths():
    text = read(ROOT / "README.md")
    assert "Admin Console" in text
    assert "Docker Bootstrap" in text
    assert "Developer Setup" in text
    assert "docs/user/admin-console.md" in text
    assert "docs/user/docker-bootstrap.md" in text
    assert "docs/developer/developer-setup.md" in text
    # Stale naming must not come back.
    assert "Admin Tool" not in text


def test_readme_has_copy_paste_admin_console_start():
    text = read(ROOT / "README.md")
    assert "install-admin-console.sh" in text
    assert "http://127.0.0.1:8090" in text


def test_readme_proxmox_command_is_the_one_its_guide_gives():
    text = read(ROOT / "README.md")
    section = text.split("### On a Proxmox VE server", 1)[1].split("\n### ", 1)[0]
    guide = read(ROOT / "docs" / "user" / "proxmox.md")
    commands = [line for line in section.splitlines() if "ems-solarflow-lxc.sh" in line]
    assert len(commands) == 1
    assert commands[0] in guide.splitlines()
    assert "](docs/user/proxmox.md)" in section
    assert (ROOT / "deploy" / "proxmox" / "ems-solarflow-lxc.sh").is_file()


def test_readme_admin_console_start_requires_no_git_checkout():
    text = read(ROOT / "README.md")
    admin_section = text.split("## Get started", 1)[1].split("\n## ", 1)[0]
    assert "install-admin-console.sh" in admin_section
    assert "git clone" not in admin_section


def test_readme_admin_console_defaults_to_host_networking():
    text = read(ROOT / "README.md")
    admin_section = text.split("## Get started", 1)[1].split("\n## ", 1)[0]
    # Normal users are never told to pass --hostnet; host networking is the
    # documented default and --bridge is the opt-in.
    assert "--hostnet" not in admin_section
    assert "host networking" in admin_section.lower()
    assert "--bridge" in admin_section


def test_readme_links_the_three_audience_doc_areas():
    text = read(ROOT / "README.md")
    assert "docs/user/" in text
    assert "docs/technical/" in text
    assert "docs/developer/" in text
    assert "docs/README.md" in text


# --- Supported hardware at a glance ---------------------------------------


def test_readme_has_supported_hardware_summary():
    text = read(ROOT / "README.md")
    assert "## Supported hardware at a glance" in text
    # The README carries a compact grouped summary, not the full compatibility
    # matrix: important hardware families stay discoverable by exact name, and
    # the detailed table is owned by docs/user/supported-setups.md.
    for model in (
        "SolarFlow 800 Pro 2",
        "SolarFlow 2400 Pro",
        "Hyper 2000",
        "Smart Meter 3CT",
        "Smart Meter D0",
        "Shelly Pro",
    ):
        assert model in text, model
    # The four-tier vocabulary is summarised (defined in full in the linked page).
    assert "Validated" in text
    assert "Family-supported" in text
    assert (
        "docs/user/supported-setups.md" in text
        or "docs/supported-setups.md" in text
    )
    # The real-hardware safety warning must stay in the README.
    assert "real power hardware" in text


def test_readme_does_not_call_mqtt_control_a_future_feature():
    """It was on the roadmap once. The word survived the feature shipping, and a
    test named for the old state is how it would survive again."""

    text = read(ROOT / "README.md")
    section = text.split("## Supported hardware at a glance", 1)[1].split("\n## ", 1)[0]
    # One line, so an assertion about a sentence survives rewrapping.
    flowed = " ".join(section.split())

    assert "MQTT control is an implemented EMS transport" in flowed
    assert "Validated on the 800 Pro 2" in flowed
    assert "future" not in flowed.lower()
    assert "planned" not in flowed.lower()


class _TableRows(HTMLParser):
    """Each row of an HTML table as (parent, position in parent, cells), each
    cell as [tag, colspan, text], plus every link the table carries."""

    def __init__(self):
        super().__init__()
        self.rows = []
        self.links = []
        self._parent = None
        self._position = 0
        self._cell = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("thead", "tbody"):
            self._parent, self._position = tag, 0
        elif tag == "tr":
            self._position += 1
            self.rows.append((self._parent, self._position, []))
        elif tag in ("th", "td"):
            self._cell = [tag, attrs.get("colspan"), ""]
            self.rows[-1][2].append(self._cell)
        elif tag == "a":
            self.links.append(attrs["href"])

    def handle_endtag(self, tag):
        if tag in ("th", "td"):
            self._cell = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell[2] += data


def _readme_hardware_table():
    text = read(ROOT / "README.md")
    assert "## Supported hardware at a glance" in text
    section = text.split("## Supported hardware at a glance", 1)[1].split("\n## ", 1)[0]
    assert "<table" in section, "the hardware table is no longer an HTML table"
    table = _TableRows()
    table.feed(section[section.index("<table"):section.index("</table>")])
    return table


def _is_group_heading(row):
    return [(tag, span) for tag, span, _ in row[2]] == [("td", "3")]


def _is_device_row(row):
    return [(tag, span) for tag, span, _ in row[2]] == [("td", None)] * 3


def test_readme_hardware_table_shades_only_its_group_headings():
    """GitHub shades every second table row (``tr:nth-child(2n)``), and a README
    cannot restyle it. As a Markdown table the device rows alternated, which
    read as noise. Each device row is therefore the first row of its own
    ``tbody`` and stays plain, and each group heading is the second row of its
    parent and is the only row shaded. A Markdown table, or a row moved into the
    wrong group element, brings the stripes back."""

    rows = _readme_hardware_table().rows
    headings = [row for row in rows if _is_group_heading(row)]
    devices = [row for row in rows if _is_device_row(row)]

    assert rows[0][:2] == ("thead", 1)
    assert [tag for tag, _, _ in rows[0][2]] == ["th"] * 3
    assert len(headings) >= 3
    assert all(position % 2 == 0 for _, position, _ in headings)
    assert len(devices) >= 10
    assert all((parent, position) == ("tbody", 1) for parent, position, _ in devices)
    assert 1 + len(headings) + len(devices) == len(rows)


def test_readme_hardware_table_links_resolve():
    """The table is HTML, so the Markdown link check in test_docs_local_links
    does not see its links."""

    links = _readme_hardware_table().links

    assert links
    for href in links:
        if href.startswith(_EXTERNAL):
            continue
        path, _, anchor = href.partition("#")
        target = ROOT / (path or "README.md")
        assert target.is_file(), href
        if anchor:
            assert anchor in _heading_anchors(target), href


def test_supported_setups_page_lives_under_user_docs():
    page = ROOT / "docs" / "user" / "supported-setups.md"
    assert page.is_file()
    text = read(page)
    # Known ZenSDK-compatible models and the roadmap/not-supported guards.
    assert "SolarFlow 800" in text
    assert "SolarFlow 2400 Pro" in text
    assert "Roadmap" in text
    assert "Not Supported" in text or "not supported" in text
    # The page has one home under docs/user/; no stale top-level copy.
    assert not (ROOT / "docs" / "supported-setups.md").exists()


def _validated_devices_rows(text):
    # Return the data rows of the "## Validated devices" ledger table as lists
    # of trimmed cell strings.
    section = text.split("## Validated devices", 1)[1].split("\n## ", 1)[0]
    rows = []
    for line in section.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if set("".join(cells)) <= set("-: "):
            continue  # separator row
        rows.append(cells)
    return rows


def test_validated_devices_ledger_ties_each_row_to_evidence():
    text = read(ROOT / "docs" / "user" / "supported-setups.md")
    rows = _validated_devices_rows(text)
    assert rows, "Validated devices ledger table not found"
    header = [h.lower() for h in rows[0]]
    assert "validated by" in header
    assert "evidence" in header
    evidence_col = header.index("evidence")
    validated_by_col = header.index("validated by")
    # Every Validated claim must carry a non-empty "Validated by" and "Evidence"
    # statement — a device only earns a ledger row with real evidence behind it.
    for row in rows[1:]:
        device = row[0]
        assert row[validated_by_col], f"{device}: missing 'Validated by'"
        assert row[evidence_col], f"{device}: missing 'Evidence'"


# --- Host hardware sizing --------------------------------------------------


def test_readme_states_the_host_memory_tiers():
    """The RAM question decides the install shape, so the router answers it."""

    text = read(ROOT / "README.md")
    section = text.split("## Hardware requirements", 1)[1].split("\n## ", 1)[0]
    for tier in ("512 MB", "1 GB", ">1 GB"):
        assert tier in section, tier
    assert "InfluxDB" in section
    assert "docs/user/hardware-requirements.md" in section


def test_the_hardware_requirements_page_covers_memory_and_raspberry_pi():
    page = ROOT / "docs" / "user" / "hardware-requirements.md"
    assert page.is_file()
    text = read(page)
    for tier in ("512 MB", "1 GB", ">1 GB"):
        assert tier in text, tier
    assert "## Raspberry Pi compatibility" in text
    assert "16 GB" in text
    # The optional half of the sizing answer: control must not appear to depend
    # on the history database.
    assert "InfluxDB" in text
    assert "arm64" in text


def test_the_hardware_page_states_the_pi3_limit_without_overclaiming_the_rest():
    """The image is built for a Pi 3; one has booted it without EMS; both are said.

    Collapsing those into one verdict is the failure mode in both directions —
    "Pi 3 works" and "Pi 3 is useless" are each wrong. The boot itself is
    recorded in docs/appliance/hardware-validation.md, the authority.
    """

    text = read(ROOT / "docs" / "user" / "hardware-requirements.md")
    section = text.split("### Raspberry Pi 3 and 3B+", 1)[1].split("\n## ", 1)[0]
    assert "built for it" in section.lower()
    assert "One Pi 3B+ has booted it" in section
    assert "never with EMS on it" in section
    assert "not tested" in section.lower() or "nobody has tested" in section
    assert "not listed as supported" in section
    assert "guaranteed" not in text.lower()


# --- Installing needs Docker, and a way to tell it worked ------------------


def test_readme_names_docker_before_the_copy_paste_install():
    """The script starts a container; without Docker it cannot work.

    The README handed out a curl|sh install without ever naming the one thing
    the machine has to have first, so the first thing a reader without Docker
    met was the installer's own error.
    """

    text = read(ROOT / "README.md")
    section = text.split("## Get started", 1)[1].split("\n## ", 1)[0]
    assert "Docker is required first" in section
    assert "Compose v2" in section
    assert "2.24.0" in section
    # Stated where the command is, not only in a linked page.
    assert section.index("Docker is required first") < section.index(
        "install-admin-console.sh"
    )
    assert "docs/user/hardware-requirements.md#software" in section


def test_readme_says_how_to_tell_the_install_worked():
    text = read(ROOT / "README.md")
    section = text.split("## Get started", 1)[1].split("\n## ", 1)[0]
    assert "http://127.0.0.1:8090" in section
    # A headless host is the usual case, and loopback is the wrong address there.
    assert "<host-ip>:8090" in section
    assert "install worked" in section


def test_the_hardware_page_owns_the_docker_prerequisite():
    """One canonical statement of what the host needs; the rest link to it."""

    text = read(ROOT / "docs" / "user" / "hardware-requirements.md")
    section = text.split("## Software", 1)[1].split("\n## ", 1)[0]
    assert "Compose v2" in section
    assert "2.24.0" in section
    assert "docker info" in section
    # docker-compose v1 is the trap: it exists, it is called something similar,
    # and the installers do not use it.
    assert "docker-compose" in section
    # The appliance image carries its own, and must not be sent shopping for it.
    assert "appliance image is the exception" in section


@pytest.mark.parametrize(
    "page",
    ["admin-console.md", "docker-bootstrap.md", "faq.md"],
)
def test_user_install_guides_state_the_docker_prerequisite(page):
    text = read(ROOT / "docs" / "user" / page)
    assert "2.24.0" in text, page
    assert "hardware-requirements.md#software" in text, page


@pytest.mark.parametrize(
    ("page", "port"),
    [("admin-console.md", "8090"), ("docker-bootstrap.md", "8080")],
)
def test_user_install_guides_name_the_url_that_proves_the_install(page, port):
    text = read(ROOT / "docs" / "user" / page)
    assert f"http://127.0.0.1:{port}" in text, page
    assert f"<host-ip>:{port}" in text, page


# --- Docs are split by audience -------------------------------------------


def test_docs_are_split_by_audience():
    assert (ROOT / "docs" / "user").is_dir()
    assert (ROOT / "docs" / "technical").is_dir()
    assert (ROOT / "docs" / "developer").is_dir()


def test_docs_index_routes_by_audience():
    text = read(ROOT / "docs" / "README.md")
    assert "## User documentation" in text
    assert "## Technical reference" in text
    assert "## Developer documentation" in text
    # The map links into the audience folders.
    assert "user/admin-console.md" in text
    assert "technical/admin-discovery.md" in text
    assert "developer/developer-setup.md" in text


def test_faq_names_every_setup_path_a_user_can_take():
    """It answered for two of the three, which made the choice look like two."""

    text = read(ROOT / "docs" / "user" / "faq.md")

    assert "Admin Console" in text
    assert "Docker Bootstrap" in text
    assert "appliance/index.md" in text
    assert "## Appliance image" in text


def test_docs_index_names_three_operating_models():
    text = read(ROOT / "docs" / "README.md")
    assert "Admin Console" in text
    assert "Docker Bootstrap" in text
    assert "Developer Setup" in text


# --- Technical knowledge is preserved at its new home ---------------------


def test_technical_docs_are_preserved():
    for path in [
        "docs/technical/admin-discovery.md",
        "docs/technical/admin-architecture.md",
        "docs/technical/architecture.md",
        "docs/technical/control-logic.md",
        "docs/technical/control-flow.md",
        "docs/technical/runtime-state.md",
        "docs/technical/configuration.md",
        "docs/technical/backup-restore.md",
        "docs/technical/influxdb.md",
    ]:
        assert (ROOT / path).exists(), path


def test_developer_docs_are_preserved():
    for path in [
        "docs/developer/developer-setup.md",
        "docs/developer/development.md",
        "docs/developer/developer.md",
        "docs/developer/testing.md",
        "docs/developer/ci-release.md",
        "docs/developer/dashboard-modern-style-guide.md",
        "docs/developer/design-notes/develop-tool-influxdb-telemetry.md",
    ]:
        assert (ROOT / path).exists(), path


def test_admin_architecture_reference_exists():
    text = read(ROOT / "docs" / "technical" / "admin-architecture.md")
    assert "EMS remains the source of truth" in text
    assert "Admin Console" in text
    assert "UI" in text and "orchestration" in text
    assert "config/config.json" in text
    assert "data/admin" in text


def test_redirect_stubs_point_to_new_paths():
    # High-value old paths keep short redirect stubs so external links survive.
    for old, new in [
        ("docs/admin.md", "user/admin-console.md"),
        ("docs/admin-discovery.md", "technical/admin-discovery.md"),
        ("docs/configuration.md", "technical/configuration.md"),
        ("docs/backup-restore.md", "technical/backup-restore.md"),
        ("docs/influxdb.md", "technical/influxdb.md"),
        ("docs/troubleshooting.md", "user/troubleshooting.md"),
        ("docs/development.md", "developer/development.md"),
    ]:
        stub = ROOT / old
        assert stub.exists(), old
        text = read(stub)
        assert "Moved" in text
        assert new in text


# --- Naming and stale copy ------------------------------------------------


def test_stale_admin_user_copy_removed():
    combined = "\n".join(
        read(ROOT / path)
        for path in [
            "README.md",
            "docs/README.md",
            "docs/user/admin-console.md",
            "docs/user/admin-setup.md",
            "docs/user/admin-maintenance.md",
            "docs/user/admin-backup-restore.md",
            "docs/user/faq.md",
        ]
        if (ROOT / path).exists()
    )
    assert "Admin Tool" not in combined
    assert "Admin (MVP)" not in combined
    assert "Admin discovery (MVP)" not in combined
    assert "Planned upgrade workflow" not in combined


# --- FAQ coverage (now under docs/user/) ----------------------------------


def test_faq_answers_admin_console_user_questions():
    text = read(ROOT / "docs" / "user" / "faq.md")
    for expected in [
        "What is the Admin Console?",
        "Should I choose Setup or Maintenance?",
        "Which setup path should I choose?",
        "What is Developer Setup?",
        "Are Admin Console backups normal EMS backups?",
        "Is the Admin Console safe to expose to the internet?",
    ]:
        assert expected in text


def test_faq_documents_admin_shared_dashboard_password():
    text = read(ROOT / "docs" / "user" / "faq.md")
    assert "same password file as the EMS Dashboard" in text
    assert "config/dashboard-auth.json" in text
    # The old "no built-in authentication" wording must be gone.
    assert "no built-in authentication" not in text.lower()


def test_faq_has_copy_paste_troubleshooting_commands():
    text = read(ROOT / "docs" / "user" / "faq.md")
    assert "The dashboard is not reachable. What should I check?" in text
    assert "Device discovery does not find my devices. What should I try?" in text
    assert "docker compose ps" in text
    assert "sh install-admin-console.sh --bridge" in text


def test_faq_explains_host_networking_default_and_bridge():
    text = read(ROOT / "docs" / "user" / "faq.md")
    assert "Why does the Admin Console use host networking by default?" in text
    assert "Can I run the Admin Console in bridge mode?" in text
    assert "sh install-admin-console.sh --bridge" in text
    start_answer = text.split(
        "### How do I start the Admin Console?", 1
    )[1].split("###", 1)[0]
    assert "--hostnet" not in start_answer


def test_faq_start_path_uses_installer_not_source_launcher():
    text = read(ROOT / "docs" / "user" / "faq.md")
    start_answer = text.split(
        "### How do I start the Admin Console?", 1
    )[1].split("###", 1)[0]
    assert "install-admin-console.sh" in start_answer
    assert "deploy/admin/start-admin-setup.sh" not in start_answer


# --- Positive, user-facing install copy (no "No Git checkout") -------------


def test_readme_recommended_admin_console_uses_positive_instruction():
    text = read(ROOT / "README.md")
    section = text.split("## Get started", 1)[1].split("\n## ", 1)[0]
    assert "Start with the Admin Console" in section
    assert "Install and start it" in section
    assert "No Git checkout" not in section


def test_user_docs_do_not_lead_with_no_git_checkout_copy():
    paths = [
        ROOT / "README.md",
        ROOT / "docs" / "user" / "admin-console.md",
        ROOT / "docs" / "user" / "admin-setup.md",
        ROOT / "docs" / "user" / "faq.md",
    ]
    combined = "\n".join(read(path) for path in paths)
    assert "No Git checkout is required" not in combined


def test_user_docs_do_not_show_old_setup_path_labels():
    combined = "\n".join(
        read(path)
        for path in (ROOT / "docs" / "user").glob("*.md")
    )
    assert "[setup/" not in combined


def test_faq_update_guidance_is_admin_first():
    text = read(ROOT / "docs" / "user" / "faq.md")
    section = text.split(
        "### What should I do before updating?", 1
    )[1].split("###", 1)[0]
    assert "Admin Console" in section
    assert "Maintenance" in section
    assert "Guided upgrade" in section
    assert "Docker Bootstrap" not in section
    assert section.index("Admin Console") < section.index("docker compose")


def test_supported_setups_next_step_uses_operating_models():
    text = read(ROOT / "docs" / "user" / "supported-setups.md")
    assert "## Next step" in text
    assert "[Admin Console](admin-console.md)" in text
    assert "[Docker Bootstrap](docker-bootstrap.md)" in text
    assert "[Developer Setup](../developer/developer-setup.md)" in text
    assert "../quickstart.md" not in text.split("## Next step", 1)[1]


def test_readme_stays_compact_router():
    text = read(ROOT / "README.md")
    assert "install-admin-console.sh" in text
    assert "install-docker.sh" not in text
    assert "git clone" not in text
    assert "docker compose exec ems python3 emsctl.py diagnose" not in text
    assert '"dry_run"' not in text
    assert len(text.splitlines()) <= README_MAX_LINES


# --- User docs stay simple; technical detail keeps its home ---------------


def test_user_troubleshooting_is_admin_first_and_not_huge():
    text = read(ROOT / "docs" / "user" / "troubleshooting.md")
    assert text.startswith("# Troubleshooting")
    assert "Admin Console" in text
    assert "Maintenance" in text
    assert "technical troubleshooting reference" in text
    assert len(text.splitlines()) <= 400
    # Docker is only a fallback, so Admin Console must lead.
    if "docker compose" in text:
        assert text.find("Admin Console") < text.find("docker compose")


def test_technical_troubleshooting_reference_exists():
    path = ROOT / "docs" / "technical" / "troubleshooting-reference.md"
    assert path.exists()
    text = read(path)
    assert "Technical" in text or "technical" in text
    assert "docker compose" in text
    assert "emsctl" in text
    assert "../user/troubleshooting.md" in text


def test_user_safety_is_checklist_not_runtime_reference():
    text = read(ROOT / "docs" / "user" / "safety.md")
    assert text.startswith("# Safety")
    assert "## When EMS starts writing" in text
    assert "## Before the first live run" in text
    assert "technical safety model" in text
    assert len(text.splitlines()) <= 250


def test_technical_safety_model_exists():
    path = ROOT / "docs" / "technical" / "safety-model.md"
    assert path.exists()
    text = read(path)
    assert "Write" in text or "write" in text
    assert "outputLimit" in text
    assert "gridOffMode" in text or "acMode" in text
    assert "../user/safety.md" in text


def test_user_admin_maintenance_is_workflow_oriented():
    text = read(ROOT / "docs" / "user" / "admin-maintenance.md")
    assert "Guided upgrade" in text
    assert "Choose the target" in text or "Choose the target version" in text
    assert "Review the plan" in text
    assert "Create a backup" in text
    assert "../technical/admin-discovery.md" in text
    forbidden = [
        "ADMIN_ALLOW_LEGACY_UNVERIFIED_UPGRADES",
        "SemVer fallback",
        "build identity",
        "release cache",
    ]
    for term in forbidden:
        assert term not in text


def test_docs_index_links_new_references():
    text = read(ROOT / "docs" / "README.md")
    assert "technical/troubleshooting-reference.md" in text
    assert "technical/safety-model.md" in text


# --- Final polish: audience routing and user-facing wording ---------------


def test_docs_index_marks_developer_setup_as_developer_path():
    text = read(ROOT / "docs" / "README.md")
    assert "Developer Setup" in text
    assert "developer" in text.lower()
    assert "contributor" in text.lower() or "source checkout" in text.lower()

    # Normal users are routed to user docs first.
    assert "Normal users should start" in text
    assert "User documentation" in text
    assert "Developer documentation" in text


def test_docs_index_operating_models_mark_developer_setup_not_for_normal_users():
    text = read(ROOT / "docs" / "README.md")
    section = text.split("## Operating models", 1)[1].split("\n## ", 1)[0]
    assert "Admin Console" in section
    assert "Docker Bootstrap" in section
    assert "Developer Setup" in section
    assert (
        "Developers" in section
        or "contributors" in section
        or "source checkout" in section
    )


def test_user_docs_hide_release_cache_internals():
    combined = "\n".join(
        read(path)
        for path in (ROOT / "docs" / "user").glob("*.md")
    )
    assert "release cache" not in combined.lower()


def test_admin_console_files_table_uses_simple_admin_state_wording():
    text = read(ROOT / "docs" / "user" / "admin-console.md")
    assert "data/admin/" in text
    assert (
        "temporary files and logs" in text
        or "temporary setup data and logs" in text
    )
    assert "release cache" not in text.lower()

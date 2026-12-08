# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""``tools/reuse_bundle_holders.py``: the bundles' copyright years follow ``licenses.json``.

A package that moves its copyright year names a holder the bundle's annotation
lacks. The tool moves that year in the annotation REUSE applies to the bundle,
and nowhere else; a holder no annotation names under any year is left to a
person, since it belongs to a package nobody has declared yet.
"""

import json
import tomllib

import pytest

from tools import reuse_bundle_holders as tool

pytestmark = pytest.mark.unit

MIT = "MIT License\n\nCopyright (c) {holder}\n\nPermission is hereby granted ..."
REUSE = """version = 1

[[annotations]]
path = "*/static/modern/assets/vendor.js"
precedence = "override"
SPDX-FileCopyrightText = "2016-2025 Svelte Contributors"
SPDX-License-Identifier = "MIT"

[[annotations]]
path = "appliance/static/modern/assets/appliance.js"
precedence = "override"
SPDX-FileCopyrightText = [
  "2026 basecubedev",
  "2016-2025 Svelte Contributors",
  "Luke Edwards",
]
SPDX-License-Identifier = "AGPL-3.0-or-later AND MIT"

[[annotations]]
path = ["admin/static/modern/assets/vendor.js", "dashboard/static/modern/assets/vendor.js", "*/static/modern/licenses.json"]
precedence = "override"
SPDX-FileCopyrightText = ["2016-2025 Svelte Contributors", "Luke Edwards"]
SPDX-License-Identifier = "MIT"
"""


def write_root(root, svelte="2016-2026 Svelte Contributors", extra=()):
    (root / "REUSE.toml").write_text(REUSE, encoding="utf-8")
    packages = [
        {"name": "clsx", "identifier": "MIT", "text": MIT.format(holder="Luke Edwards <luke.edwards05@gmail.com> (lukeed.com)")},
        {"name": "svelte", "identifier": "MIT", "text": MIT.format(holder=svelte)},
        *({"name": name, "identifier": "MIT", "text": MIT.format(holder=holder)} for name, holder in extra),
    ]
    for app in tool.BUNDLES:
        directory = root / app / "static" / "modern"
        directory.mkdir(parents=True)
        (directory / "licenses.json").write_text(json.dumps(packages), encoding="utf-8")
    return root


def declared_by(root):
    return [tool.declared(annotation) for annotation in tomllib.loads((root / "REUSE.toml").read_text(encoding="utf-8"))["annotations"]]


def test_a_moved_year_is_moved_in_the_annotations_the_bundles_take_and_nowhere_else(tmp_path):
    root = write_root(tmp_path)

    made, lacking = tool.fix(root)

    assert made == [("2016-2025 Svelte Contributors", "2016-2026 Svelte Contributors")] * 2
    assert lacking == []
    assert declared_by(root) == [
        ["2016-2025 Svelte Contributors"],
        ["2026 basecubedev", "2016-2026 Svelte Contributors", "Luke Edwards"],
        ["2016-2026 Svelte Contributors", "Luke Edwards"],
    ]
    assert tool.plan(root) == ([], [])
    assert tool.fix(root) == ([], [])


def test_a_holder_no_annotation_names_under_any_year_is_left_to_a_person(tmp_path):
    root = write_root(tmp_path, svelte="2016-2025 Svelte Contributors", extra=[("esm-env", "2024 Ben McCann")])
    before = (root / "REUSE.toml").read_text(encoding="utf-8")

    made, lacking = tool.fix(root)

    assert made == []
    assert len(lacking) == 2
    assert all("2024 Ben McCann is named by a license text but not by the annotation" in line for line in lacking)
    assert (root / "REUSE.toml").read_text(encoding="utf-8") == before


def test_a_year_another_bundle_still_names_stays_in_the_annotation_they_share(tmp_path):
    """The Admin keeps the old Svelte, the others take the new one: the shared annotation needs both, so only the Appliance's moves."""

    root = write_root(tmp_path)
    admin = root / "admin" / "static" / "modern" / "licenses.json"
    admin.write_text(admin.read_text(encoding="utf-8").replace("2016-2026", "2016-2025"), encoding="utf-8")

    moves, lacking = tool.plan(root)

    assert moves == [(1, "2016-2025 Svelte Contributors", "2016-2026 Svelte Contributors")]
    assert len(lacking) == 1
    assert lacking[0].startswith("admin/static/modern/assets/vendor.js, admin/static/modern/licenses.json, ")
    assert lacking[0].endswith(": 2016-2026 Svelte Contributors is named by a license text but not by the annotation")


def test_two_new_years_of_one_name_move_only_one_old_holder(tmp_path):
    """One stale holder can become one new holder; the second new year is left to a person."""

    root = write_root(tmp_path, extra=[("svelte-next", "2016-2027 Svelte Contributors")])

    moves, lacking = tool.plan(root)

    assert moves == [
        (1, "2016-2025 Svelte Contributors", "2016-2026 Svelte Contributors"),
        (2, "2016-2025 Svelte Contributors", "2016-2026 Svelte Contributors"),
    ]
    assert len(lacking) == 2
    assert all(line.endswith(": 2016-2027 Svelte Contributors is named by a license text but not by the annotation") for line in lacking)


def test_a_holder_written_twice_in_its_annotation_is_left_to_a_person(tmp_path):
    root = write_root(tmp_path)
    reuse = root / "REUSE.toml"
    reuse.write_text(
        reuse.read_text(encoding="utf-8").replace(
            '  "Luke Edwards",\n]',
            '  "Luke Edwards",\n]\n# was "2016-2025 Svelte Contributors" before',
        ),
        encoding="utf-8",
    )
    before = reuse.read_text(encoding="utf-8")

    made, lacking = tool.fix(root)

    assert made == [("2016-2025 Svelte Contributors", "2016-2026 Svelte Contributors")]
    assert lacking == ["REUSE.toml: 2016-2025 Svelte Contributors is not written once as a plain string in its annotation"]
    assert '# was "2016-2025 Svelte Contributors" before' in reuse.read_text(encoding="utf-8")
    assert reuse.read_text(encoding="utf-8") != before


def test_an_annotation_that_does_not_start_a_line_stops_the_fix_before_it_writes(tmp_path):
    """An indented header is valid TOML but splits the file differently; a move could land in the wrong annotation."""

    root = write_root(tmp_path)
    reuse = root / "REUSE.toml"
    reuse.write_text(reuse.read_text(encoding="utf-8").replace("\n[[annotations]]\npath = \"appliance", "\n  [[annotations]]\npath = \"appliance"), encoding="utf-8")
    before = reuse.read_text(encoding="utf-8")

    with pytest.raises(ValueError, match="does not start on a line of its own"):
        tool.fix(root)

    assert reuse.read_text(encoding="utf-8") == before


def test_the_command_names_a_moved_year_and_moves_it_only_when_told(tmp_path, capsys):
    root = write_root(tmp_path)

    assert tool.main(["--root", str(root)]) == 1
    assert "2016-2025 Svelte Contributors should read 2016-2026 Svelte Contributors" in capsys.readouterr().err
    assert tool.main(["--root", str(root), "--fix"]) == 0
    assert tool.main(["--root", str(root)]) == 0


def test_the_repository_s_annotations_name_every_holder_the_builds_list():
    assert tool.plan() == ([], [])

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Compare the Modern bundles' annotations in ``REUSE.toml`` with ``licenses.json``.

Each Modern build writes ``licenses.json`` beside its bundle: the license text
of every package the bundle carries. The annotation ``REUSE.toml`` applies to
the bundle and to that file names the holders those texts name. A package that
moves its copyright year, as Svelte does each January, names a holder the
annotation lacks, and ``tests/test_reuse_compliance.py`` fails.

    python3 -I tools/reuse_bundle_holders.py         names what the annotations lack
    python3 -I tools/reuse_bundle_holders.py --fix   moves the years, then names what is left

The fix moves only a year: it replaces a holder the annotation names and no
license text names any longer by the one a text names under the same name with
another year. A holder no annotation names under any year belongs to a new
package, whose license someone reads before it is declared. Standard library
only, so the push job of the dependency refresh runs it isolated.
"""

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REUSE = "REUSE.toml"
BUNDLES = {
    "dashboard": "dashboard/static/modern/assets/vendor.js",
    "admin": "admin/static/modern/assets/vendor.js",
    "appliance": "appliance/static/modern/assets/appliance.js",
}
TEMPLATE = re.compile(r"\[yyyy\]|<year>|\[name of copyright owner\]", re.IGNORECASE)
_COPYRIGHT_LINE = re.compile(r"\s*Copyright(?:\s*\([cC]\)|\s*©)?\s+(?![a-z])(.+)")
_RANGE = r"\d{4}(?:\s*-\s*(?:\d{4}|present))?"
_YEARS = re.compile(rf"{_RANGE}(?:\s*,\s*{_RANGE})*\s+")
_BLOCK = re.compile(r"(?m)^(?=\[\[annotations\]\][ \t]*$)")


def holders(text):
    """The copyright holders a license text names, each with its years."""

    for line in text.splitlines():
        match = _COPYRIGHT_LINE.match(line)
        if match and not TEMPLATE.search(line):
            holder = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", match.group(1))
            holder = re.sub(r"\s*<[^>]*>", "", holder)
            yield re.sub(r"\s*\([^)]*\)\s*$", "", holder).strip()


def listed(root, app):
    """The packages the build of ``app`` lists in its ``licenses.json``."""

    return json.loads((root / app / "static" / "modern" / "licenses.json").read_text(encoding="utf-8"))


def _pattern(glob):
    parts = re.split(r"(\*\*/|\*\*|\*)", glob)
    wildcard = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*"}
    return re.compile("".join(wildcard.get(part, re.escape(part)) for part in parts))


def _paths(annotation):
    return annotation["path"] if isinstance(annotation["path"], list) else [annotation["path"]]


def declared(annotation):
    """The holders ``annotation`` names, as a list."""

    found = annotation["SPDX-FileCopyrightText"]
    return [found] if isinstance(found, str) else list(found)


def annotation_index(annotations, path):
    """The index of the annotation REUSE applies to ``path``: the last one that matches, ``None`` for none."""

    found = None
    for index, annotation in enumerate(annotations):
        if any(_pattern(glob).fullmatch(path) for glob in _paths(annotation)):
            found = index
    return found


def _name(holder):
    match = _YEARS.match(holder)
    return holder[match.end() :] if match else holder


def plan(root=ROOT):
    """The years to move, as ``(annotation index, old holder, new holder)``, and the holders a move cannot settle."""

    annotations = tomllib.loads((root / REUSE).read_text(encoding="utf-8"))["annotations"]
    needed = {}
    lacking = []
    for app, bundle in BUNDLES.items():
        names = {holder for package in listed(root, app) for holder in holders(package["text"])}
        for path in (bundle, f"{app}/static/modern/licenses.json"):
            index = annotation_index(annotations, path)
            if index is None:
                lacking.append(f"{path}: no annotation applies to it")
            else:
                needed.setdefault(index, {}).setdefault(path, set()).update(names)
    moves = []
    for index, by_path in sorted(needed.items()):
        names = set().union(*by_path.values())
        have = declared(annotations[index])
        taken = set()
        for holder in sorted(names - set(have)):
            stale = [old for old in have if old not in names and old not in taken and _name(old) == _name(holder)]
            if len(stale) == 1:
                taken.add(stale[0])
                moves.append((index, stale[0], holder))
            else:
                paths = ", ".join(sorted(by_path))
                lacking.append(f"{paths}: {holder} is named by a license text but not by the annotation")
    return moves, lacking


def fix(root=ROOT):
    """Move the years :func:`plan` finds in ``REUSE.toml``; returns the moves made and what is left."""

    moves, lacking = plan(root)
    path = root / REUSE
    blocks = _BLOCK.split(path.read_text(encoding="utf-8"))
    if len(blocks) - 1 != len(tomllib.loads("".join(blocks))["annotations"]):
        raise ValueError(f"{REUSE}: an annotation does not start on a line of its own")
    made = []
    for index, old, new in moves:
        block = blocks[index + 1]
        if block.count(f'"{old}"') != 1:
            lacking.append(f"{REUSE}: {old} is not written once as a plain string in its annotation")
            continue
        blocks[index + 1] = block.replace(f'"{old}"', f'"{new}"')
        made.append((old, new))
    text = "".join(blocks)
    tomllib.loads(text)
    if made:
        path.write_text(text, encoding="utf-8")
    return made, lacking


def main(argv=None):
    parser = argparse.ArgumentParser(description=f"Compare the Modern bundles' annotations in {REUSE} with licenses.json.")
    parser.add_argument("--root", default=str(ROOT), help="repository root")
    parser.add_argument("--fix", action="store_true", help="move the years a license text moved")
    args = parser.parse_args(argv)
    root = Path(args.root)

    if args.fix:
        made, lacking = fix(root)
        for old, new in made:
            print(f"{REUSE}: {old} -> {new}")
    else:
        moves, lacking = plan(root)
        lacking = [f"{REUSE}: {old} should read {new} (--fix moves it)" for _index, old, new in moves] + lacking
    for problem in lacking:
        print(problem, file=sys.stderr)
    return 1 if lacking else 0


if __name__ == "__main__":
    raise SystemExit(main())

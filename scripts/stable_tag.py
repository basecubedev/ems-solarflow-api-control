#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Name the newest published release ``stable`` on the source, EMS and Admin images.

    scripts/stable_tag.py

``stable`` follows the releases the way ``latest`` follows ``main``, and the
Admin installer installs it unless told otherwise. Each run names the newest
release whose three images are all published under its tag: a tag
``vX.Y.Z`` with no suffix, the newest among the repository's tags as they
stand when it runs. A release whose images are not all tagged yet is passed
over, and its own run names it once they are. So a run leaves the same answer
whichever release started it, and losing a run that GitHub cancelled while it
waited in the queue loses nothing.

A tag counts as not published only when the registry answers 404 each time it
is asked over about twenty seconds, since a tag pushed a moment ago can still
be answered 404 once. Any other failure to read stops the run, so a registry
that cannot be read never moves ``stable`` back to an older release.

The source image is tagged first and the Admin image last, each keeping its
digest (``docker buildx imagetools create``) and checked against it without
credentials, as the release run checks its own tags. While a move runs, or
after one that failed partway, ``stable`` can name the new source beside the
old binaries; the source of every binary stays under its own release tag, and
the next run puts all three on one release.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import image_sources  # noqa: E402

STABLE_TAG = "stable"
IMAGES = (
    "ghcr.io/basecubedev/ems-solarflow-sources",
    "ghcr.io/basecubedev/ems-solarflow-api-control",
    "ghcr.io/basecubedev/ems-solarflow-admin",
)
RELEASE_PATTERN = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
MISSING_ATTEMPTS = 4


def release_version(tag):
    """``(major, minor, patch)`` of a release tag; ``None`` for a pre-release or another product's tag."""

    match = RELEASE_PATTERN.fullmatch(str(tag or ""))
    return tuple(int(part) for part in match.groups()) if match else None


def releases_newest_first(tags):
    return sorted({tag for tag in tags if release_version(tag)}, key=release_version, reverse=True)


def repository_tags(run=subprocess.run):
    """The tags on ``origin`` now, read from the remote rather than the checkout."""

    listing = run(
        ["git", "ls-remote", "--tags", "--refs", "origin"],
        check=True, capture_output=True, text=True,
    ).stdout
    return [line.split("refs/tags/", 1)[1] for line in listing.splitlines() if "refs/tags/" in line]


def served_digest(reference, attempts=MISSING_ATTEMPTS, pause=3.0, sleep=time.sleep):
    """The digest the registry serves ``reference`` as, or ``None`` when it answers 404 every time it is asked.

    A tag pushed a moment ago can still be answered 404, so one answer is not
    taken for a missing tag; any answer other than 404 is raised at once.
    """

    registry, repository, ref = image_sources.parse_reference(reference)
    source = image_sources.Registry(registry, repository).authenticate()
    for attempt in range(attempts):
        try:
            data = source.manifest_bytes(ref, missing_is_final=True)
        except image_sources.ImageError as error:
            if getattr(error.__cause__, "code", None) != 404:
                raise
            if attempt + 1 < attempts:
                sleep(pause * (attempt + 1))
            continue
        return "sha256:" + hashlib.sha256(data).hexdigest()
    return None


def newest_published(tags, digest_of=served_digest):
    """``(release, digests)`` of the newest release all three images carry; ``(None, None)`` when none does."""

    for release in releases_newest_first(tags):
        digests = []
        for image in IMAGES:
            digest = digest_of(f"{image}:{release}")
            if digest is None:
                break
            digests.append(digest)
        else:
            return release, digests
    return None, None


def move(release, digests, *, run=subprocess.run, verify=image_sources.verify):
    """Tag each image's ``release`` as ``stable`` by its digest, and check it."""

    if len(digests) != len(IMAGES):
        raise ValueError(f"{len(digests)} digests for {len(IMAGES)} images")
    for image, digest in zip(IMAGES, digests):
        run(
            ["docker", "buildx", "imagetools", "create", "-t", f"{image}:{STABLE_TAG}", f"{image}@{digest}"],
            check=True,
        )
        verify(f"{image}:{STABLE_TAG}", digest)


def main(argv=None, *, tags_of=repository_tags, digest_of=served_digest, mover=move):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.parse_args(argv)
    try:
        release, digests = newest_published(tags_of(), digest_of)
        if release is None:
            print("stable-tag: no release has all three images published", file=sys.stderr)
            return 1
        mover(release, digests)
    except (image_sources.ImageError, subprocess.CalledProcessError, OSError) as error:
        print(f"stable-tag: {error}", file=sys.stderr)
        return 1
    print(f"{STABLE_TAG} names {release} on {', '.join(IMAGES)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

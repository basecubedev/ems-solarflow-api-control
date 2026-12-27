# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Which release `stable` names on the GHCR images, and how it is moved."""

from __future__ import annotations

import hashlib
import subprocess
import urllib.error

import pytest

from scripts import image_sources, stable_tag

pytestmark = [pytest.mark.unit]

SOURCES, EMS, ADMIN = stable_tag.IMAGES

TAGS = [
    "v0.10.20",
    "v0.11.9",
    "v0.11.12",
    "v0.12.0-rc1",
    "appliance-image-v0.6.3",
    "appliance-manager-v0.7.3",
    "appliance-image-latest",
]


def _sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _digest(image, release):
    return "sha256:" + _sha256(f"{image}:{release}")


class _Registry:
    """Answers for the tags it was given, ``None`` (a 404) for every other one."""

    def __init__(self, published, failing=()):
        self.published = set(published)
        self.failing = set(failing)
        self.read = []

    def digest_of(self, reference):
        self.read.append(reference)
        if reference in self.failing:
            raise image_sources.ImageError(f"{reference}: 503 Service Unavailable")
        image, release = reference.rsplit(":", 1)
        return _digest(image, release) if reference in self.published else None


def _everywhere(*releases):
    return [f"{image}:{release}" for release in releases for image in stable_tag.IMAGES]


def test_releases_are_ordered_by_number_not_by_text():
    assert stable_tag.releases_newest_first(["v0.99.99", "v1.0.0", "v0.100.0", "v0.9.0"]) == [
        "v1.0.0", "v0.100.0", "v0.99.99", "v0.9.0",
    ]


def test_pre_releases_and_other_products_tags_are_no_releases():
    assert stable_tag.releases_newest_first(TAGS) == ["v0.11.12", "v0.11.9", "v0.10.20"]
    assert stable_tag.releases_newest_first(["v0.12.0-rc1", "stable", "latest", "0.11.12"]) == []


def test_the_newest_release_with_all_three_images_is_named():
    registry = _Registry(_everywhere("v0.11.12", "v0.11.9", "v0.12.0-rc1"))

    release, digests = stable_tag.newest_published(TAGS, registry.digest_of)

    assert release == "v0.11.12"
    assert digests == [_digest(image, "v0.11.12") for image in stable_tag.IMAGES]
    assert registry.read == _everywhere("v0.11.12")


def test_an_older_line_patched_later_leaves_stable_on_the_newest_release():
    registry = _Registry(_everywhere("v0.11.12", "v0.10.21"))

    assert stable_tag.newest_published([*TAGS, "v0.10.21"], registry.digest_of)[0] == "v0.11.12"


def test_a_newer_release_still_being_tagged_is_passed_over_until_its_own_run():
    registry = _Registry([*_everywhere("v0.11.12"), f"{SOURCES}:v0.11.13", f"{EMS}:v0.11.13"])
    tags = [*TAGS, "v0.11.13"]

    assert stable_tag.newest_published(tags, registry.digest_of)[0] == "v0.11.12"
    assert f"{ADMIN}:v0.11.13" in registry.read

    registry.published.add(f"{ADMIN}:v0.11.13")
    assert stable_tag.newest_published(tags, registry.digest_of)[0] == "v0.11.13"


def test_a_run_started_by_an_older_release_names_the_newest_one_whose_run_was_cancelled():
    registry = _Registry(_everywhere("v0.11.12", "v0.11.14", "v0.12.0"))

    assert stable_tag.newest_published([*TAGS, "v0.11.14", "v0.12.0"], registry.digest_of)[0] == "v0.12.0"


def test_a_registry_that_cannot_be_read_never_moves_stable_back():
    registry = _Registry(_everywhere("v0.11.12", "v0.11.9"), failing=[f"{EMS}:v0.11.12"])

    with pytest.raises(image_sources.ImageError):
        stable_tag.newest_published(TAGS, registry.digest_of)

    assert not any(reference.endswith(":v0.11.9") for reference in registry.read)


def test_no_published_release_names_nothing():
    assert stable_tag.newest_published(TAGS, _Registry([]).digest_of) == (None, None)


class _Served:
    """A registry whose answers to one tag come in the order given; the last one repeats."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.asked = []

    def __call__(self, registry, repository):
        self.registry = (registry, repository)
        return self

    def authenticate(self):
        return self

    def manifest_bytes(self, reference, missing_is_final=False):
        self.asked.append((reference, missing_is_final))
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _http_error(code):
    try:
        raise urllib.error.HTTPError("https://ghcr.io/v2/x", code, "status", {}, None)
    except urllib.error.HTTPError as error:
        try:
            raise image_sources.ImageError(f"https://ghcr.io/v2/x: {code}") from error
        except image_sources.ImageError as wrapped:
            return wrapped


def _served_digest(monkeypatch, served):
    monkeypatch.setattr(image_sources, "Registry", served)
    pauses = []
    return stable_tag.served_digest(f"{ADMIN}:v0.11.13", sleep=pauses.append), pauses


def test_a_served_tag_is_known_by_the_digest_of_its_bytes(monkeypatch):
    served = _Served(b'{"manifests": []}')

    assert _served_digest(monkeypatch, served) == ("sha256:" + _sha256('{"manifests": []}'), [])
    assert served.registry == ("ghcr.io", "basecubedev/ems-solarflow-admin")
    assert served.asked == [("v0.11.13", True)]


def test_a_tag_answered_404_once_after_its_push_is_asked_for_again(monkeypatch):
    served = _Served(_http_error(404), b"{}")

    assert _served_digest(monkeypatch, served) == ("sha256:" + _sha256("{}"), [3.0])
    assert len(served.asked) == 2


def test_only_a_tag_answered_404_every_time_is_not_published(monkeypatch):
    served = _Served(_http_error(404))

    assert _served_digest(monkeypatch, served) == (None, [3.0, 6.0, 9.0])
    assert len(served.asked) == stable_tag.MISSING_ATTEMPTS


@pytest.mark.parametrize(
    "failure",
    [_http_error(401), _http_error(403), _http_error(500), image_sources.ImageError("timed out")],
)
def test_any_other_answer_is_raised_at_once(monkeypatch, failure):
    served = _Served(failure)

    with pytest.raises(image_sources.ImageError):
        _served_digest(monkeypatch, served)
    assert len(served.asked) == 1


def test_another_answer_after_a_404_is_raised_and_never_taken_for_a_missing_tag(monkeypatch):
    served = _Served(_http_error(404), _http_error(500))

    with pytest.raises(image_sources.ImageError):
        _served_digest(monkeypatch, served)
    assert len(served.asked) == 2


def test_the_tags_are_read_from_the_remote():
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(
            argv, 0,
            stdout="1111\trefs/tags/v0.11.12\n2222\trefs/tags/appliance-image-v0.6.3\n",
        )

    assert stable_tag.repository_tags(run) == ["v0.11.12", "appliance-image-v0.6.3"]
    assert calls == [["git", "ls-remote", "--tags", "--refs", "origin"]]


class _Mover:
    def __init__(self, failing=None):
        self.failing = failing
        self.events = []

    def run(self, argv, check):
        assert check is True
        self.events.append(("create", argv))

    def verify(self, reference, digest):
        self.events.append(("verify", reference, digest))
        if reference.startswith(f"{self.failing}:"):
            raise image_sources.ImageError(f"{reference} cannot be pulled without credentials")


def test_each_image_keeps_its_digest_the_source_first_and_the_admin_last():
    mover = _Mover()
    digests = [_digest(image, "v0.11.12") for image in stable_tag.IMAGES]

    stable_tag.move("v0.11.12", digests, run=mover.run, verify=mover.verify)

    expected = []
    for image, digest in zip(stable_tag.IMAGES, digests):
        expected += [
            ("create", ["docker", "buildx", "imagetools", "create", "-t", f"{image}:stable", f"{image}@{digest}"]),
            ("verify", f"{image}:stable", digest),
        ]
    assert mover.events == expected


def test_an_image_nobody_can_pull_stops_the_move_before_the_next_image():
    mover = _Mover(failing=SOURCES)
    digests = [_digest(image, "v0.11.12") for image in stable_tag.IMAGES]

    with pytest.raises(image_sources.ImageError):
        stable_tag.move("v0.11.12", digests, run=mover.run, verify=mover.verify)

    assert [event[1][-1] for event in mover.events if event[0] == "create"] == [f"{SOURCES}@{digests[0]}"]


def test_a_digest_missing_for_an_image_moves_nothing():
    mover = _Mover()

    with pytest.raises(ValueError):
        stable_tag.move("v0.11.12", ["sha256:" + "0" * 64] * 2, run=mover.run, verify=mover.verify)

    assert mover.events == []


def _main(registry, tags=TAGS, failure=None):
    moved = []

    def mover(release, digests):
        moved.append((release, digests))
        if failure:
            raise failure

    return stable_tag.main([], tags_of=lambda: tags, digest_of=registry.digest_of, mover=mover), moved


def test_the_newest_published_release_is_moved(capsys):
    code, moved = _main(_Registry(_everywhere("v0.11.12")))

    assert code == 0
    assert moved == [("v0.11.12", [_digest(image, "v0.11.12") for image in stable_tag.IMAGES])]
    assert "stable names v0.11.12" in capsys.readouterr().out


def test_a_run_with_nothing_published_fails_and_moves_nothing(capsys):
    assert _main(_Registry([])) == (1, [])
    assert "no release has all three images published" in capsys.readouterr().err


def test_a_registry_that_cannot_be_read_fails_the_run_and_moves_nothing(capsys):
    assert _main(_Registry(_everywhere("v0.11.12"), failing=[f"{SOURCES}:v0.11.12"])) == (1, [])
    assert "stable-tag:" in capsys.readouterr().err


@pytest.mark.parametrize(
    "failure",
    [
        image_sources.ImageError("not served"),
        subprocess.CalledProcessError(1, ["docker"]),
    ],
)
def test_a_failed_move_fails_the_run(failure, capsys):
    code, moved = _main(_Registry(_everywhere("v0.11.12")), failure=failure)

    assert (code, [release for release, _ in moved]) == (1, ["v0.11.12"])
    assert "stable-tag:" in capsys.readouterr().err

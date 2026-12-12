# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The release list comes from a CI-published catalogue, not from the API.

Every visit to Maintenance -> Upgrade used to spend a dozen unauthenticated
GitHub API calls -- the release list plus one ``git/trees`` read of half a
megabyte per eligible tag -- against a limit of sixty an hour per address, and
a failed check was retried on the next reload. A few visits after an upgrade
emptied the budget, and an empty budget emptied the list down to whatever was
cached. CI now answers both questions once, with a token, and publishes one
file the Admin reads over the content CDN. The API path stays as the fallback
for an Admin that cannot read the catalogue, and a catalogue that cannot be
trusted is ``None`` rather than an empty list, because "could not be read" must
never turn into "there are no releases".
"""

import http.client
import io
import json
import os
import sys
import threading
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

import pytest

from admin.release_catalogue import (
    CATALOGUE_MAX_BYTES,
    CATALOGUE_SCHEMA,
    load_release_catalogue,
    release_catalogue_source,
)
from admin.releases import ReleaseManager

import test_admin_releases as harness

pytestmark = [
    pytest.mark.admin,
    pytest.mark.contract,
    pytest.mark.simulation,
]


def _entry(tag, *, channel="stable", prerelease=False, resources=True, published="2026-09-13T00:00:00Z"):
    return {
        "tag": tag,
        "name": tag,
        "channel": channel,
        "prerelease": prerelease,
        "published_at": published,
        "resources_present": resources,
    }


def _document(*entries, schema=CATALOGUE_SCHEMA, main_resources=True):
    return {
        "schema": schema,
        "generated_at": "2026-09-15T00:00:00Z",
        "main_resources_present": main_resources,
        "releases": list(entries),
    }


def _catalogue(*entries, main_resources=True):
    return {"releases": list(entries), "main_resources_present": main_resources}


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def _serving(document):
    raw = json.dumps(document).encode("utf-8") if not isinstance(document, bytes) else document

    def opener(request, timeout=None):
        return _Response(raw)

    return opener


def _failing(request, timeout=None):
    raise urllib.error.URLError("network down")


# --- the loader ------------------------------------------------------------


def test_a_valid_catalogue_yields_its_releases(tmp_path):
    releases = load_release_catalogue(
        "https://example.test/release-catalogue.json",
        cache_path=tmp_path / "cache.json",
        urlopen=_serving(_document(_entry("v0.10.4"), _entry("v0.9.0"))),
    )

    assert [item["tag"] for item in releases["releases"]] == ["v0.10.4", "v0.9.0"]
    assert releases["releases"][0]["resources_present"] is True
    assert releases["main_resources_present"] is True


def test_a_malformed_catalogue_is_none_not_empty(tmp_path):
    """"Could not be read" must not become "there are no releases"."""

    for document in (b"not json", _document({"tag": "nonsense"}), _document(_entry("v0.10.4"), schema=99)):
        assert load_release_catalogue(
            "https://example.test/release-catalogue.json",
            cache_path=tmp_path / "cache.json",
            urlopen=_serving(document),
        ) is None


def test_an_oversized_catalogue_is_refused(tmp_path):
    raw = b'{"schema": 1, "releases": [' + b" " * (CATALOGUE_MAX_BYTES + 1) + b"]}"

    assert load_release_catalogue(
        "https://example.test/release-catalogue.json",
        cache_path=tmp_path / "cache.json",
        urlopen=_serving(raw),
    ) is None


def test_a_transport_failure_uses_a_fresh_cache_and_otherwise_none(tmp_path):
    cache = tmp_path / "cache.json"
    load_release_catalogue(
        "https://example.test/release-catalogue.json",
        cache_path=cache,
        urlopen=_serving(_document(_entry("v0.10.4"))),
    )

    cached = load_release_catalogue(
        "https://example.test/release-catalogue.json", cache_path=cache, urlopen=_failing
    )
    assert [item["tag"] for item in cached["releases"]] == ["v0.10.4"]

    assert load_release_catalogue(
        "https://example.test/release-catalogue.json",
        cache_path=tmp_path / "absent.json",
        urlopen=_failing,
    ) is None


def test_a_catalogue_from_the_cache_says_when_it_was_fetched(tmp_path):
    cache = tmp_path / "cache.json"
    load_release_catalogue(
        "https://example.test/release-catalogue.json", cache_path=cache, urlopen=_serving(_document(_entry("v0.10.4")))
    )
    fetched = datetime.now(timezone.utc).timestamp() - 3600
    os.utime(cache, (fetched, fetched))

    cached = load_release_catalogue("https://example.test/release-catalogue.json", cache_path=cache, urlopen=_failing)

    assert cached["cached_at"] == datetime.fromtimestamp(fetched, timezone.utc).isoformat().replace("+00:00", "Z")


def test_a_listing_from_the_cached_catalogue_is_checked_as_of_its_fetch(tmp_path):
    cache = tmp_path / "cache.json"
    url = "https://example.test/release-catalogue.json"
    load_release_catalogue(url, cache_path=cache, urlopen=_serving(_document(_entry("v0.10.4"))))
    fetched = datetime.now(timezone.utc).timestamp() - 3600
    os.utime(cache, (fetched, fetched))
    manager = _manager(tmp_path, release_catalogue_source(url, cache_path=cache, urlopen=_failing))

    manager.list_releases(for_upgrade=True)

    assert manager._read_check()["checked_at"] == datetime.fromtimestamp(fetched, timezone.utc).isoformat().replace("+00:00", "Z")


def test_a_listing_that_starts_while_another_records_its_check_leaves_that_check_its_time(tmp_path):
    """Listing A has read the cached catalogue and waits in its running identity;
    listing B starts and waits in its catalogue read; A then records its check."""

    cache = tmp_path / "cache.json"
    url = "https://example.test/release-catalogue.json"
    load_release_catalogue(url, cache_path=cache, urlopen=_serving(_document(_entry("v0.10.4"))))
    fetched = datetime.now(timezone.utc).timestamp() - 3600
    os.utime(cache, (fetched, fetched))
    cached = release_catalogue_source(url, cache_path=cache, urlopen=_failing)
    b_reading, b_go, a_in_identity, a_go = (threading.Event() for _ in range(4))

    def source():
        if threading.current_thread().name == "B":
            b_reading.set()
            assert b_go.wait(10)
        return cached()

    manager = _manager(tmp_path, source)
    running_identity = manager._running_identity

    def identity():
        if threading.current_thread().name == "A":
            a_in_identity.set()
            assert a_go.wait(10)
        return running_identity()

    manager._running_identity = identity
    a = threading.Thread(target=manager.list_releases, kwargs={"for_upgrade": True}, name="A")
    b = threading.Thread(target=manager.list_releases, kwargs={"for_upgrade": False}, name="B")
    a.start()
    assert a_in_identity.wait(10)
    b.start()
    assert b_reading.wait(10)
    a_go.set()
    a.join(10)
    b_go.set()
    b.join(10)

    assert not a.is_alive() and not b.is_alive()
    assert manager._read_check()["checked_at"] == datetime.fromtimestamp(fetched, timezone.utc).isoformat().replace("+00:00", "Z")


def test_a_catalogue_that_names_no_release_is_trusted(tmp_path):
    assert load_release_catalogue(
        "https://example.test/release-catalogue.json",
        cache_path=tmp_path / "cache.json",
        urlopen=_serving(_document()),
    ) == {"releases": [], "main_resources_present": True}


# --- the release manager -----------------------------------------------------


def _manager(tmp_path, source, *, api_opener=None, running_tag="latest", cache_latest=True, running=None):
    data = tmp_path / "data"
    if cache_latest:
        harness._write_cached(data, "latest")
    else:
        data.mkdir(parents=True, exist_ok=True)
    running = running or {
        "digest": "sha256:" + "l" * 64,
        "labels": {
            "de.basecubedev.ems.channel": "latest",
            "de.basecubedev.ems.build_serial": "169",
            "de.basecubedev.ems.release_tag": "latest",
            "org.opencontainers.image.version": "latest",
            "org.opencontainers.image.revision": "d" * 40,
            "de.basecubedev.ems.build_id": "latest-x",
            "de.basecubedev.ems.contains_release": "v0.10.4",
        },
    }
    return ReleaseManager(
        data_dir=data,
        project_dir=harness._project_compose(tmp_path, running_tag),
        urlopen=api_opener or harness._opener(),
        docker=harness._FakeDocker(
            container=harness._running_container(running_tag),
            images={harness._ref(running_tag): running},
        ),
        release_source=source,
    )


def test_the_listing_asks_the_api_for_nothing_when_the_catalogue_answers(tmp_path):
    api_calls = []

    def counting(request, timeout=None):
        api_calls.append(request.full_url)
        raise AssertionError(f"unexpected API call: {request.full_url}")

    manager = _manager(
        tmp_path,
        lambda: _catalogue(_entry("v0.10.4"), _entry("v0.10.3"), _entry("v0.9.0", published="2026-07-07T00:00:00Z")),
        api_opener=counting,
    )
    result = manager.list_releases()
    by_tag = {item["tag"]: item for item in result["releases"]}

    assert api_calls == []
    assert set(by_tag) >= {"v0.10.4", "v0.10.3", "v0.9.0", "latest"}
    assert by_tag["v0.10.4"]["docker_supported"] is True
    assert by_tag["latest"]["docker_supported"] is True
    assert by_tag["v0.9.0"]["upgrade_state"] == "downgrade_blocked"
    assert result["default_release"] != "v0.9.0"


def test_a_release_whose_resources_are_absent_is_not_docker_supported(tmp_path):
    manager = _manager(tmp_path, lambda: _catalogue(_entry("v0.10.4"), _entry("v0.10.3", resources=False)))
    by_tag = {item["tag"]: item for item in manager.list_releases()["releases"]}

    assert by_tag["v0.10.3"]["docker_supported"] is False
    assert "missing" in by_tag["v0.10.3"]["reason"]


def test_release_candidates_keep_their_channel(tmp_path):
    manager = _manager(tmp_path, lambda: _catalogue(_entry("v0.11.0-RC1", channel="rc", prerelease=True)))
    by_tag = {item["tag"]: item for item in manager.list_releases()["releases"]}

    assert by_tag["v0.11.0-RC1"]["channel"] == "rc"
    assert by_tag["v0.11.0-RC1"]["prerelease"] is True


def test_an_unusable_catalogue_falls_back_to_the_api(tmp_path):
    """``None`` from the source is "ask the API", never "show nothing"."""

    manager = _manager(tmp_path, lambda: None, api_opener=harness._opener(payload=harness._two_line_payload()))
    by_tag = {item["tag"]: item for item in manager.list_releases()["releases"]}

    assert "v0.10.3" in by_tag


def test_a_raising_source_never_breaks_the_listing(tmp_path):
    def broken():
        raise RuntimeError("catalogue exploded")

    manager = _manager(tmp_path, broken, api_opener=harness._opener(payload=harness._two_line_payload()))

    assert "v0.10.3" in {item["tag"] for item in manager.list_releases()["releases"]}


def test_the_production_source_reads_the_public_catalogue(tmp_path):
    source = release_catalogue_source(
        "https://example.test/release-catalogue.json",
        cache_path=tmp_path / "cache.json",
        urlopen=_serving(_document(_entry("v0.10.4"))),
    )

    assert [item["tag"] for item in source()["releases"]] == ["v0.10.4"]


# --- the CI builder ----------------------------------------------------------


def test_the_builder_records_what_the_admin_used_to_ask_for(tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import release_catalogue as builder

    complete = {"tree": [{"path": p, "type": "blob"} for p in (
        "config.template.json", "docker-compose.example.yml", "install-docker.sh",
        "install-docker.ps1", "deploy/docker/compose.influxdb.yml",
    )]}
    incomplete = {"tree": [{"path": "README.md", "type": "blob"}]}
    listing = [
        {"tag_name": "v0.10.4", "name": "v0.10.4", "published_at": "2026-09-13T00:00:00Z", "prerelease": False, "draft": False},
        {"tag_name": "v0.11.0-RC1", "name": "rc", "published_at": "2026-09-14T00:00:00Z", "prerelease": True, "draft": False},
        {"tag_name": "v0.9.0", "name": "v0.9.0", "published_at": "2026-07-07T00:00:00Z", "prerelease": False, "draft": False},
        {"tag_name": "appliance-image-v0.3.1", "name": "appliance", "prerelease": False, "draft": False},
        {"tag_name": "v0.8.0", "name": "draft", "prerelease": False, "draft": True},
    ]

    def opener(request, timeout=None):
        url = request.full_url
        if "/releases?" in url:
            return _Response(json.dumps(listing if "page=1" in url else []).encode())
        tree = complete if "/git/trees/v0.9.0" not in url else incomplete
        return _Response(json.dumps(tree).encode())

    payload = builder.build_catalogue("token", opener=opener)
    by_tag = {item["tag"]: item for item in payload["releases"]}

    assert payload["schema"] == CATALOGUE_SCHEMA
    assert payload["main_resources_present"] is True
    assert list(by_tag) == ["v0.11.0-RC1", "v0.10.4", "v0.9.0"]
    assert by_tag["v0.11.0-RC1"]["channel"] == "rc"
    assert by_tag["v0.10.4"]["resources_present"] is True
    assert by_tag["v0.9.0"]["resources_present"] is False

    out = tmp_path / "release-catalogue.json"
    builder.write_catalogue(out, payload)
    assert [item["tag"] for item in load_release_catalogue(out)["releases"]] == ["v0.11.0-RC1", "v0.10.4", "v0.9.0"]


def test_lists_admits_exactly_the_tags_the_builder_writes():
    """The verify job asks ``lists`` whether a Release's tag can appear in the
    catalogue at all. A Manager or image Release never does, and expecting its
    tag turned a correct catalogue red."""

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import release_catalogue as builder

    tags = [
        "v0.10.15", "v0.11.0-RC1", "appliance-manager-v0.3.13",
        "appliance-image-v0.3.9", "appliance-image-ci-25", "latest",
    ]
    listing = [
        {"tag_name": tag, "name": tag, "published_at": "2026-10-16T00:00:00Z", "prerelease": False, "draft": False}
        for tag in tags
    ]

    def opener(request, timeout=None):
        if "/releases?" in request.full_url:
            return _Response(json.dumps(listing if "page=1" in request.full_url else []).encode())
        return _Response(json.dumps({"tree": []}).encode())

    written = {item["tag"] for item in builder.build_catalogue("token", opener=opener)["releases"]}

    assert "v0.10.15" in written and "appliance-manager-v0.3.13" not in written
    assert {tag for tag in tags if builder.main(["lists", tag]) == 0} == written


def test_the_rolling_channel_needs_no_api_call_either(tmp_path):
    """`latest` used to be the one row still read from `git/trees/main`."""

    api_calls = []

    def counting(request, timeout=None):
        api_calls.append(request.full_url)
        raise AssertionError(f"unexpected API call: {request.full_url}")

    manager = _manager(
        tmp_path,
        lambda: _catalogue(_entry("v0.10.4"), main_resources=False),
        api_opener=counting,
        cache_latest=False,
    )
    by_tag = {item["tag"]: item for item in manager.list_releases()["releases"]}

    assert api_calls == []
    assert by_tag["latest"]["docker_supported"] is False
    assert "missing" in by_tag["latest"]["reason"]


def test_placing_the_running_build_costs_one_container_read_per_listing(tmp_path):
    """Reading the channel off the running image must not multiply `docker ps`.

    The rolling decision now asks the running identity several times per
    listing; it is read once per request and forgotten at the next, so a
    container replaced between requests is still seen fresh.
    """

    class Counting(harness._FakeDocker):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.container_reads = 0

        def inspect_container(self, name):
            self.container_reads += 1
            return super().inspect_container(name)

    data = tmp_path / "data"
    data.mkdir()
    running = {
        "digest": "sha256:" + "l" * 64,
        "labels": {
            "de.basecubedev.ems.channel": "latest",
            "de.basecubedev.ems.build_serial": "169",
            "de.basecubedev.ems.release_tag": "latest",
            "org.opencontainers.image.version": "latest",
            "org.opencontainers.image.revision": "d" * 40,
            "de.basecubedev.ems.build_id": "latest-x",
            "de.basecubedev.ems.contains_release": "v0.10.4",
        },
    }
    docker = Counting(
        container=harness._running_container("latest"),
        images={harness._ref("latest"): running},
    )
    manager = ReleaseManager(
        data_dir=data,
        project_dir=harness._project_compose(tmp_path, "latest"),
        urlopen=harness._opener(),
        docker=docker,
        release_source=lambda: _catalogue(_entry("v0.10.4"), _entry("v0.9.0")),
    )

    manager.list_releases()
    first = docker.container_reads
    manager.list_releases()

    assert first <= 2
    assert docker.container_reads == 2 * first


def test_the_builder_records_an_unknown_ref_as_absent_and_aborts_on_anything_else(tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import release_catalogue as builder

    def not_found(request, timeout=None):
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)

    def rate_limited(request, timeout=None):
        raise urllib.error.HTTPError(request.full_url, 403, "rate limit", {}, None)

    assert builder.tree_has_resources("v0.0.1", "token", opener=not_found) is False
    with pytest.raises(urllib.error.HTTPError):
        builder.tree_has_resources("v0.10.4", "token", opener=rate_limited)


def test_a_rolling_install_can_select_the_release_it_was_built_past(tmp_path):
    """Seen on a live console: on `latest` (serial 170, built from v0.10.4),
    v0.10.4 was "older than the running EMS build" and not selectable. It is a
    rollback inside the 0.8 line: selectable, named as one, never the proposal.
    Neither is the rolling channel itself: an upgrade proposes stable releases
    only (owner 2026-11-13).
    """

    manager = _manager(tmp_path, lambda: _catalogue(_entry("v0.10.4"), _entry("v0.10.3"), _entry("v0.9.0", published="2026-07-07T00:00:00Z")))
    result = manager.list_releases()
    by_tag = {item["tag"]: item for item in result["releases"]}

    assert by_tag["v0.10.4"]["upgrade_state"] == "rollback_available"
    assert by_tag["v0.10.4"]["selectable"] is True
    assert "rollback" in by_tag["v0.10.4"]["reason"]
    assert by_tag["v0.10.3"]["selectable"] is True
    assert by_tag["v0.9.0"]["upgrade_state"] == "downgrade_blocked"
    assert result["default_release"] is None
    assert result["latest_stable"] is None


# --- the rolling build's identity ------------------------------------------

LATEST_DIGEST = "sha256:" + "a" * 64
LATEST_REVISION = "4aa9d7afe1473bdbbf9acdba02a58147e5cac68c"


def _latest(**changes):
    entry = {
        "digest": LATEST_DIGEST,
        "revision": LATEST_REVISION,
        "build_serial": 388,
        "created_at": "2026-12-12T11:16:30.156Z",
        "contains_release": "v0.11.4",
    }
    entry.update(changes)
    return entry


def _running_latest(*, digest, serial):
    return {
        "digest": digest,
        "labels": {
            "de.basecubedev.ems.channel": "latest",
            "de.basecubedev.ems.build_serial": str(serial),
            "de.basecubedev.ems.release_tag": "latest",
            "org.opencontainers.image.version": "latest",
            "org.opencontainers.image.revision": "b" * 40,
            "org.opencontainers.image.created": "2026-12-05T03:10:00Z",
            "de.basecubedev.ems.build_id": f"latest-x-{serial}",
            "de.basecubedev.ems.contains_release": "v0.11.3",
        },
    }


def test_a_catalogue_names_the_rolling_build_it_was_written_beside(tmp_path):
    document = {**_document(_entry("v0.11.4")), "latest": _latest()}
    catalogue = load_release_catalogue(
        "https://example.test/release-catalogue.json",
        cache_path=tmp_path / "cache.json",
        urlopen=_serving(document),
    )

    assert catalogue["latest"] == _latest()
    assert load_release_catalogue(
        "https://example.test/release-catalogue.json",
        cache_path=tmp_path / "cache.json",
        urlopen=_failing,
    )["latest"] == _latest()


@pytest.mark.parametrize(
    "latest",
    [
        "4aa9d7a",
        _latest(digest="sha256:short"),
        _latest(revision="4aa9d7a"),
        _latest(build_serial=True),
        _latest(build_serial=0),
        _latest(build_serial="388"),
        _latest(created_at="yesterday"),
        _latest(contains_release="main"),
    ],
)
def test_a_rolling_build_the_catalogue_cannot_be_held_to_is_left_out_and_the_releases_stay(tmp_path, latest):
    document = {**_document(_entry("v0.11.4")), "latest": latest}
    catalogue = load_release_catalogue(
        "https://example.test/release-catalogue.json",
        cache_path=tmp_path / "cache.json",
        urlopen=_serving(document),
    )

    assert "latest" not in catalogue
    assert [item["tag"] for item in catalogue["releases"]] == ["v0.11.4"]


class _Registry:
    def __init__(self, answer):
        self.answer = answer
        self.asked = []

    def image(self, repository, tag):
        self.asked.append((repository, tag))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def _empty_api(request, timeout=None):
    if "/releases?" in request.full_url:
        return _Response(b"[]")
    return _Response(json.dumps({"tree": []}).encode())


def test_the_builder_records_the_rolling_build_the_registry_serves_now(tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import release_catalogue as builder
    from admin.admin_update import EMS_IMAGE_REPO

    labels = {
        "org.opencontainers.image.revision": LATEST_REVISION,
        "org.opencontainers.image.created": "2026-12-12T11:16:30.156Z",
        "de.basecubedev.ems.build_serial": "388",
        "de.basecubedev.ems.channel": "latest",
        "de.basecubedev.ems.contains_release": "v0.11.4",
    }
    registry = _Registry((LATEST_DIGEST, labels))

    payload = builder.build_catalogue("token", opener=_empty_api, registry=registry)

    assert registry.asked == [(EMS_IMAGE_REPO, "latest")]
    assert payload["latest"] == _latest()
    out = tmp_path / "release-catalogue.json"
    builder.write_catalogue(out, payload)
    assert load_release_catalogue(out)["latest"] == _latest()


def test_the_builder_writes_the_catalogue_without_a_rolling_build_it_cannot_read(capsys):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import release_catalogue as builder
    from scripts.resolve_canary_builds import BlockedPrecondition

    unreadable = builder.build_catalogue(
        "token", opener=_empty_api, registry=_Registry(BlockedPrecondition("ghcr.io is down"))
    )
    cut_short = builder.build_catalogue(
        "token", opener=_empty_api, registry=_Registry(http.client.IncompleteRead(b"{", 120))
    )
    unlabelled = builder.build_catalogue(
        "token", opener=_empty_api, registry=_Registry((LATEST_DIGEST, {"org.opencontainers.image.revision": LATEST_REVISION}))
    )

    assert "latest" not in unreadable and "latest" not in unlabelled and "latest" not in cut_short
    assert cut_short["releases"] == []
    assert unreadable["releases"] == [] and unreadable["main_resources_present"] is False
    assert "ghcr.io is down" in capsys.readouterr().err


def test_the_rolling_build_that_runs_is_already_installed_and_not_offered_again(tmp_path):
    manager = _manager(
        tmp_path,
        lambda: {**_catalogue(_entry("v0.11.4")), "latest": _latest()},
        running=_running_latest(digest=LATEST_DIGEST, serial=388),
    )
    result = manager.list_releases()
    latest = {item["tag"]: item for item in result["releases"]}["latest"]

    assert latest["upgrade_state"] == "already_current"
    assert latest["selectable"] is False
    assert latest["build"] == _latest()
    assert result["running_build"] == {
        "revision": "b" * 40,
        "build_serial": 388,
        "created_at": "2026-12-05T03:10:00Z",
    }


def test_a_newer_rolling_build_is_named_newer_with_its_build(tmp_path):
    manager = _manager(
        tmp_path,
        lambda: {**_catalogue(_entry("v0.11.4")), "latest": _latest()},
        running=_running_latest(digest="sha256:" + "c" * 64, serial=370),
    )
    latest = {item["tag"]: item for item in manager.list_releases()["releases"]}["latest"]

    assert latest["upgrade_state"] == "upgrade_available"
    assert latest["selectable"] is True
    assert latest["build"]["revision"] == LATEST_REVISION


def test_without_the_catalogue_s_rolling_build_the_local_image_never_makes_latest_current(tmp_path):
    """The local `latest` tag is what was pulled last, not what main has now."""

    manager = _manager(
        tmp_path,
        lambda: _catalogue(_entry("v0.11.4")),
        running=_running_latest(digest=LATEST_DIGEST, serial=388),
    )
    result = manager.list_releases()
    latest = {item["tag"]: item for item in result["releases"]}["latest"]

    assert latest["selectable"] is True
    assert latest["upgrade_state"] is None
    assert latest["build"] is None


def test_a_catalogue_from_the_cache_names_the_rolling_build_but_never_makes_it_current(tmp_path):
    """A cached copy may be a day old, and a newer `latest` may be out since."""

    manager = _manager(
        tmp_path,
        lambda: {**_catalogue(_entry("v0.11.4")), "latest": _latest(), "cached_at": "2026-12-12T08:00:00Z"},
        running=_running_latest(digest=LATEST_DIGEST, serial=388),
    )
    latest = {item["tag"]: item for item in manager.list_releases()["releases"]}["latest"]

    assert latest["build"] == _latest()
    assert latest["upgrade_state"] is None
    assert latest["selectable"] is True


def _running_by_image_id(tmp_path, catalogue, running):
    image_id = "sha256:" + "9" * 64

    class RunningByImageId(harness._FakeDocker):
        def inspect_container_image_id(self, name):
            return image_id

    data = tmp_path / "data"
    data.mkdir()
    manager = ReleaseManager(
        data_dir=data,
        project_dir=harness._project_compose(tmp_path, "latest"),
        urlopen=harness._opener(),
        docker=RunningByImageId(
            container=harness._running_container("latest"),
            images={image_id: running},
        ),
        release_source=lambda: catalogue,
    )
    return {item["tag"]: item for item in manager.list_releases()["releases"]}["latest"]


def test_a_cached_catalogue_naming_the_running_build_never_calls_it_newer(tmp_path):
    """Without a local `latest` tag the rolling channel would read as a switch."""

    latest = _running_by_image_id(
        tmp_path,
        {**_catalogue(_entry("v0.11.4")), "latest": _latest(), "cached_at": "2026-12-12T08:00:00Z"},
        _running_latest(digest=LATEST_DIGEST, serial=388),
    )

    assert latest["build"] == _latest()
    assert latest["upgrade_state"] is None
    assert latest["selectable"] is True


def test_a_cached_catalogue_naming_another_build_leaves_latest_a_channel_switch(tmp_path):
    latest = _running_by_image_id(
        tmp_path,
        {**_catalogue(_entry("v0.11.4")), "latest": _latest(), "cached_at": "2026-12-12T08:00:00Z"},
        _running_latest(digest="sha256:" + "c" * 64, serial=370),
    )

    assert latest["upgrade_state"] == "upgrade_available"
    assert latest["selectable"] is True


def test_a_listing_never_compares_with_the_rolling_build_an_earlier_catalogue_named(tmp_path):
    """The second catalogue cannot be read, so the listing asks the API."""

    answers = [{**_catalogue(_entry("v0.11.4")), "latest": _latest()}, None]
    manager = _manager(tmp_path, lambda: answers.pop(0), running=_running_latest(digest=LATEST_DIGEST, serial=388))

    first = {item["tag"]: item for item in manager.list_releases()["releases"]}["latest"]
    second = {item["tag"]: item for item in manager.list_releases()["releases"]}["latest"]

    assert first["selectable"] is False
    assert second["selectable"] is True
    assert second["build"] is None


def test_a_setup_names_no_running_build(tmp_path):
    manager = _manager(
        tmp_path,
        lambda: {**_catalogue(_entry("v0.11.4")), "latest": _latest()},
        running=_running_latest(digest=LATEST_DIGEST, serial=388),
    )
    result = manager.list_releases(for_upgrade=False)

    assert result["running_build"] is None
    assert {item["tag"]: item for item in result["releases"]}["latest"]["selectable"] is True

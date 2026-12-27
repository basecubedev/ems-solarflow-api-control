# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Release discovery and setup-resource caching for the Admin wizard."""

import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from admin.container_names import resolve_ems_container_name
from admin.install_context import detect_install_context
from admin.image_identity import (
    ROLLBACK_AVAILABLE,
    ALREADY_CURRENT,
    DOWNGRADE_BLOCKED,
    IDENTITY_UNKNOWN,
    OLDER_THAN_RUNNING_BUILD,
    ImageIdentity,
    assess_upgrade,
    identify_image,
    same_release_line,
)
from ems.file_io import atomic_write_bytes


REPO = "basecubedev/ems-solarflow-api-control"
DOCKER_IMAGE_REPOSITORY = f"ghcr.io/{REPO}"
# 30 rather than 100. A release with assets is roughly 40 KB of JSON, and the
# appliance publishes an image build with nineteen of them every week, so a
# hundred-entry page grows past the 2 MiB a page may be -- and one oversized page
# used to take the whole catalogue down to "GitHub releases are unavailable".
GITHUB_RELEASES_PER_PAGE = 30
GITHUB_RELEASES_URL = (
    f"https://api.github.com/repos/{REPO}/releases?per_page={GITHUB_RELEASES_PER_PAGE}"
)
# Two products publish releases from this repository and only one of them is an
# EMS system build. The appliance cuts an image build and a Manager release of
# its own, tagged outside the ``v*`` namespace, and every one of those used to
# take a slot in a single fixed page: a weekly image build fills a 50-entry
# window in under a year, at which point `latest_stable` is None and the console
# proposed nothing for an update, or the rolling `latest` for a setup, without a
# warning, because the fetch itself succeeded. So the page is followed to its end, up to a bound, and
# a release whose tag is not a version is not a candidate to begin with.
GITHUB_RELEASE_PAGES = 17
# EMS image reference in a compose file; group 1 is the tag (may be ``latest``)
# or, when the ref is digest-pinned, the ``sha256:...`` digest. A digest ref has
# no detectable release tag, so identity comes from the image's OCI labels.
COMPOSE_IMAGE_RE = re.compile(
    rf"ghcr\.io/{re.escape(REPO)}[@:]([^\s\"'{{}}]+)",
    re.IGNORECASE,
)
# User-facing copy for the two identity-based blocks (kept short for the UI).
OLDER_THAN_RUNNING_BUILD_REASON = (
    "Target is older than the running EMS build. Guided Upgrade only supports "
    "upgrades. Use Backup/Restore for recovery flows."
)
IDENTITY_UNKNOWN_REASON = (
    "Guided Upgrade cannot verify this release is newer than the running EMS "
    "build. Use Backup/Restore for recovery flows."
)
# Shown while the target image is not local yet: selection stays allowed and the
# real check runs (pulling the image) during Guided Upgrade.
IDENTITY_UNVERIFIED_REASON = (
    "Guided Upgrade verifies this target's build identity (pulling the image if "
    "needed) before making any changes."
)
ALREADY_CURRENT_REASON = "Already running this EMS build."
ROLLBACK_REASON = (
    "Earlier patch in the release line you are running. Selectable as a "
    "rollback; it is not an upgrade."
)
RELEASE_CHECK_FILE = "release-check.json"
RELEASE_CHECK_VERSION = 1

DEVELOPMENT_CATALOGUE_UNREADABLE = (
    "The development build catalogue could not be read, so no development "
    "builds are listed."
)
# What the identity assessment actually weighed. These two are readings of the
# running image itself; every other basis is a comparison against something that
# is not necessarily installed.
PROVEN_BASES = frozenset({"digest", "build_serial"})

BLOCKING_UPGRADE_REASONS = {
    OLDER_THAN_RUNNING_BUILD: OLDER_THAN_RUNNING_BUILD_REASON,
    DOWNGRADE_BLOCKED: OLDER_THAN_RUNNING_BUILD_REASON,
    IDENTITY_UNKNOWN: IDENTITY_UNKNOWN_REASON,
}
TAG_PATTERN = re.compile(r"^v?[0-9A-Za-z][0-9A-Za-z._-]{0,127}$")
# The git revision embedded in an immutable dev tag's ``-<sha>-<run>-<attempt>``.
_DEV_TAG_REVISION_PATTERN = re.compile(r"-([0-9a-f]{7,40})-[1-9][0-9]*-[1-9][0-9]*$")
VERSION_PATTERN = re.compile(
    r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$"
)
MIN_ADMIN_VERSION = (0, 8, 0, (1,))

RESOURCE_PATHS = {
    "config_template": "config.template.json",
    "compose_example": "docker-compose.example.yml",
    "install_linux": "install-docker.sh",
    "install_windows": "install-docker.ps1",
    "deploy_docker_dir": "deploy/docker",
}
CONFIG_TEMPLATE_NAME = "config.template.json"
# A release tree may carry the template at the canonical config/ path or, for
# older releases, at its root.
ARCHIVE_TEMPLATE_PATHS = ("config/config.template.json", CONFIG_TEMPLATE_NAME)
REQUIRED_FILES = {
    CONFIG_TEMPLATE_NAME,
    "docker-compose.example.yml",
    "install-docker.sh",
    "install-docker.ps1",
}


class ReleaseError(Exception):
    """Expected release operation failure suitable for an API response."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class ReleasePageTooLarge(ValueError):
    """One page of the release list exceeded what this will read.

    A ValueError so an older caller still treats it as a fetch failure; caught
    by name where losing one page must not lose the whole catalogue.
    """


def default_admin_data_dir():
    configured = os.environ.get("EMS_ADMIN_DATA_DIR")
    if configured:
        return Path(configured)
    project_root = Path(__file__).resolve().parent.parent
    return project_root / "data" / "admin"


def _utc_now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _version(tag):
    match = VERSION_PATTERN.fullmatch(str(tag))
    if not match:
        return None
    major, minor, patch = (int(part) for part in match.groups()[:3])
    prerelease = match.group(4)
    if prerelease is None:
        prerelease_key = (1,)
    else:
        prerelease_key = (0,) + tuple(
            (0, int(part)) if part.isdigit() else (1, part.lower())
            for part in prerelease.split(".")
        )
    return major, minor, patch, prerelease_key


def _version_text(tag):
    return str(tag)[1:] if str(tag).startswith("v") else str(tag)


def _development_tag_revision(tag):
    """Return the git revision embedded in an immutable dev tag, or ``""``."""

    match = _DEV_TAG_REVISION_PATTERN.search(str(tag or ""))
    return match.group(1) if match else ""


def resources_present(paths) -> bool:
    """Whether a release tree carries every setup resource the Admin installs.

    One rule for two readers: the Admin's own per-tag check against the GitHub
    tree, and the CI script that records the answer in the release catalogue so
    that installations no longer have to ask.
    """

    paths = {str(path) for path in paths}
    resource_files = REQUIRED_FILES - {CONFIG_TEMPLATE_NAME}
    has_template = any(path in paths for path in ARCHIVE_TEMPLATE_PATHS)
    return (
        resource_files.issubset(paths)
        and has_template
        and any(path.startswith("deploy/docker/") for path in paths)
    )


def _is_admin_version(tag):
    return tag == "latest" or bool(
        _version(tag) and _version(tag) >= MIN_ADMIN_VERSION
    )


def _is_release_candidate(tag, github_prerelease=False):
    parsed = _version(tag)
    return bool(github_prerelease or (parsed and parsed[3][0] == 0))


def _is_backwards(baseline, tag):
    """Whether ``tag`` is a lower version than ``baseline``, where both are known."""

    current = _version(baseline)
    selected = _version(tag)
    return bool(current and selected and selected < current)


def _blocks_as_downgrade(baseline, tag):
    """Whether moving from ``baseline`` to ``tag`` leaves its release line.

    Only the patch may go backwards. Inside one line the two builds read the
    same config schema and the same database, so undoing a bad patch is a move
    an operator is allowed to make; a minor or major step down is not, and that
    is where the one-way migrations are.
    """

    if not _is_backwards(baseline, tag):
        return False
    return not same_release_line(_version(tag), _version(baseline))


def _downgrade_baseline(active, prepared, rolling=None):
    """Where the installation stands, as a tag the version policy can read.

    A concrete installed release is authoritative; a prepared (downloaded, not
    installed) release never raises the baseline above the installed one.

    ``rolling`` is where a running rolling ``latest`` stands. ``latest`` is
    built from main, so it sits at or above every published tag and belongs to
    the line of the newest one: moving from it to another build in that line is
    a patch move, and moving to an older line is the downgrade this exists to
    refuse. Without it a running ``latest`` had no comparable version at all and
    every older release passed the policy unchallenged -- which is how a console
    running a v0.8 build came to offer v0.7.0 as its default.
    """

    if active and _version(active):
        return active
    if rolling and _version(rolling):
        return rolling
    concrete = [tag for tag in (active, prepared) if _version(tag)]
    if concrete:
        return max(concrete, key=_version)
    return active or prepared


def _catalogued_identity(build):
    """The rolling build a release catalogue names, as an identity to compare with the running one."""

    if not build:
        return None
    return ImageIdentity(
        digest=build["digest"],
        revision=build["revision"],
        channel="latest",
        build_serial=build["build_serial"],
        release_tag="latest",
        contains_release=build.get("contains_release"),
    )


def _names_running(build, running):
    """True when a catalogue's rolling build is the image that runs, by its digest."""

    return bool(build and running.digest and build["digest"] == running.digest)


def _build_of(identity):
    """What the listing tells about the build that runs: its commit, serial and build time."""

    return {
        "revision": identity.revision,
        "build_serial": identity.build_serial,
        "created_at": identity.labels.get("org.opencontainers.image.created"),
    }


def _has_build_identity(identity):
    """True when an image identity carries a comparable build signal."""

    return identity.build_serial is not None or bool(identity.digest)



def _safe_tag(tag):
    value = str(tag or "").strip()
    if not TAG_PATTERN.fullmatch(value):
        raise ReleaseError("Invalid release tag.")
    return value


class ReleaseManager:
    def __init__(
        self,
        data_dir=None,
        project_dir=None,
        urlopen=None,
        resource_checker=None,
        docker=None,
        development_source=None,
        known_good=None,
        release_source=None,
    ):
        explicit_data_dir = data_dir is not None
        self.data_dir = Path(data_dir) if explicit_data_dir else default_admin_data_dir()
        self.releases_dir = self.data_dir / "releases"
        self.state_dir = self.data_dir / "state"
        # An explicitly isolated data directory (tests and offline tooling) must
        # not accidentally treat the developer checkout's compose image as its
        # active deployment. Production construction omits ``data_dir`` and
        # reads the install's compose file, never the Admin's own code root.
        self.project_dir = (
            Path(project_dir)
            if project_dir is not None
            else self.data_dir.parent
            if explicit_data_dir
            else None
        )
        self._urlopen = urlopen or urllib.request.urlopen
        self._resource_checker = resource_checker or self._check_remote_resources
        # Optional callable that returns candidate development-build descriptors
        # (from a registry/CI index). ``None`` keeps the catalogue release-only.
        self._development_source = development_source
        self._release_source = release_source
        # Read-only Docker inspector (``inspect_container``/``inspect_image``) used
        # to read build identity. ``None`` disables identity checks entirely, so
        # release selection falls back to SemVer/tag reasoning only.
        self._docker = docker
        # Known-good store (``.current()`` → the installed baseline record) used
        # only as a digest-matched fallback for the installed release tag when a
        # digest-pinned Compose image is not locally inspectable. Lazily defaults
        # to the state directory's store.
        self._known_good = known_good
        self._identity_cache = {}
        self._running_identity_memo = None
        self._resource_checks = {}
        # Versioned tags this manager has seen in a catalogue fetch, so a
        # later verification places a running rolling `latest` the same way
        # the listing that offered the target did.
        self._newest_seen_tags = set()
        self._catalogued_latest = None
        self._catalogued_latest_fresh = False

    def list_releases(self, *, for_upgrade=True):
        """Return the release catalogue.

        ``for_upgrade`` (the default) applies the upgrade-only safety gate: the
        running EMS build identity is inspected and proven downgrades / older
        builds are marked non-selectable. Guided **Setup** (a fresh install) has
        no running build to protect, so it calls with ``for_upgrade=False`` and
        every supported release with available Docker resources stays selectable.
        """

        self._forget_running_identity()
        try:
            return self._list_releases(for_upgrade=for_upgrade)
        finally:
            self._forget_running_identity()

    def _list_releases(self, *, for_upgrade):
        cached = self._cached_manifests()
        warnings = []
        remote = []
        remote_available = True
        checked_at = None
        self._catalogued_latest = None
        catalogued = self._catalogued_releases()
        if catalogued is not None:
            remote, checked_at = catalogued
        else:
            try:
                remote = self._fetch_release_metadata()
            except (OSError, ValueError, urllib.error.URLError) as exc:
                remote_available = False
                warnings.append(f"GitHub releases are unavailable: {exc}")
            else:
                warnings.extend(getattr(self, "_release_page_warnings", []))

        by_tag = {item["tag"]: item for item in remote}
        self._newest_seen_tags.update(
            tag for tag in by_tag if _version(tag) and _is_admin_version(tag)
        )
        latest_build = self._catalogued_latest
        latest_target = (
            _catalogued_identity(latest_build) if self._catalogued_latest_fresh else None
        )
        by_tag["latest"] = {
            "tag": "latest",
            "name": "latest",
            "published_at": None,
            "github_prerelease": False,
            "kind": "tag",
            "build": dict(latest_build) if latest_build else None,
        }
        from admin.system_build import classify_channel

        for tag, manifest in cached.items():
            # Development builds come only from the live catalogue; never
            # resurrect a pruned one from a stale local cache as a ghost entry.
            if classify_channel(tag) == "development":
                continue
            item = by_tag.setdefault(
                tag,
                {
                    "tag": tag,
                    "name": tag,
                    "published_at": None,
                    "github_prerelease": False,
                    "kind": "tag" if tag == "latest" else "release",
                },
            )
            item["prepared"] = True

        active = self.detect_active_release()
        prepared = self._selected_release(cached)
        baseline = _downgrade_baseline(active, prepared)
        policy_baseline = _downgrade_baseline(
            active, prepared, self._rolling_baseline(by_tag) if for_upgrade else None
        )
        # A fresh install has no running build to compare against: skip the
        # (Docker-touching) identity read and let every supported release stand.
        running = self._running_identity() if for_upgrade else ImageIdentity()
        running_known = _has_build_identity(running) if for_upgrade else False
        for item in by_tag.values():
            tag = item["tag"]
            item.setdefault("prepared", False)
            item["active"] = tag == active
            item["version"] = None if tag == "latest" else (
                _version_text(tag) if _version(tag) else None
            )
            item["kind"] = item.get("kind", "release")
            rc = _is_release_candidate(tag, item.pop("github_prerelease", False))
            eligible = _is_admin_version(tag)
            resources = (
                True
                if tag in cached
                else self._resource_status(
                    "main" if tag == "latest" else tag,
                    check_remote=remote_available,
                )
                if eligible
                else False
            )
            # Setup offers every supported release; only the upgrade flow applies
            # the downgrade / build-identity gate against the running build.
            downgrade = for_upgrade and self._is_downgrade(baseline, tag)
            # SemVer downgrade stays authoritative; the build-identity verdict
            # only adds blocks when the running build is actually known.
            assessment = (
                self._assess_upgrade(
                    tag,
                    running,
                    running_known,
                    baseline,
                    target=latest_target if tag == "latest" else None,
                )
                if for_upgrade and not downgrade
                else None
            )
            # Only where nothing was proven does the rolling baseline get a
            # say. A build serial or a digest is evidence about the running
            # build and decides on its own; where `latest` stands on the version
            # line is an inference from the fact that it is built from main, and
            # inference must not overrule evidence -- doing that turned a target
            # with a provably newer build serial into a refused downgrade.
            #
            # A "semver" verdict is not evidence here: with no concrete release
            # installed it compares against whatever was last *downloaded*, so a
            # rolling installation with v0.7.0 sitting in its cache was told
            # v0.7.0 is what it is already running.
            if assessment is not None and assessment.basis not in PROVEN_BASES:
                downgrade = downgrade or self._is_downgrade(policy_baseline, tag)
            state = (
                DOWNGRADE_BLOCKED if downgrade
                else assessment.state if assessment
                else None
            )
            if (
                tag == "latest"
                and latest_target is None
                and (state == ALREADY_CURRENT or _names_running(latest_build, running))
            ):
                state = None
            warning = assessment.warning if assessment else None
            item["upgrade_state"] = state
            item["upgrade_warning"] = warning
            # Only a proven-older target blocks selection. An unverifiable target
            # (image not local yet) stays selectable; prepare / Guided Upgrade
            # pull and verify it before any change. ``latest`` is a rolling
            # channel and is never blocked as older here, and already current
            # only where a catalogue read now says which build it is: the local
            # ``latest`` tag is whatever was pulled last, and a cached catalogue
            # may be a day old.
            identity_block = (
                running_known and state == OLDER_THAN_RUNNING_BUILD and tag != "latest"
            )
            identity_noop = (
                running_known
                and state == ALREADY_CURRENT
                and (tag != "latest" or latest_target is not None)
            )
            item["channel"] = (
                "latest"
                if tag == "latest"
                else "legacy"
                if _version(tag) and not eligible
                else "rc"
                if rc
                else "stable"
                if _version(tag)
                else "unknown"
            )
            item["stable"] = item["channel"] in ("stable", "legacy") and not rc
            item["prerelease"] = rc
            item["admin_supported"] = eligible
            item["docker_supported"] = bool(eligible and resources is True)
            # "Could not be checked" is not "is not there". Both used to remove a
            # release from the catalogue, and since the check is an
            # unauthenticated GitHub call made once per eligible tag, a rate
            # limit emptied the list down to whatever happened to be downloaded
            # already -- which is how an installation running a v0.8 build was
            # offered v0.7.0 as its default. An unverifiable release stays
            # selectable and carries the reason; preparing it downloads the
            # resources and fails with a real error if they are genuinely
            # missing, which is a better answer than a silent disappearance.
            item["selectable"] = bool(
                item["admin_supported"]
                and (resources is True or (resources is None and remote_available))
                and not downgrade
                and not identity_block
                and not identity_noop
            )
            if not eligible:
                item["reason"] = (
                    "Admin Setup supports Docker releases from v0.8.0 onward"
                    if _version(tag)
                    else "This tag is not supported by Admin Setup"
                )
            elif resources is False:
                item["reason"] = "Docker setup resources are missing for this release."
            elif resources is None:
                item["reason"] = "Docker setup resources could not be verified."
            elif downgrade:
                item["reason"] = (
                    "Downgrades are not supported by the setup assistant. "
                    "Use Backup/Restore flow instead."
                )
            elif identity_block:
                item["reason"] = OLDER_THAN_RUNNING_BUILD_REASON
            elif identity_noop:
                item["reason"] = ALREADY_CURRENT_REASON
            elif running_known and state == IDENTITY_UNKNOWN:
                item["reason"] = IDENTITY_UNVERIFIED_REASON
            elif state == ROLLBACK_AVAILABLE or _is_backwards(policy_baseline, tag):
                item["reason"] = ROLLBACK_REASON
            elif warning:
                item["reason"] = warning
            elif tag == "latest":
                item["reason"] = (
                    "Rolling Docker channel, not a stable release"
                    + (
                        "; switching from a stable release requires extra caution"
                        if _version(baseline)
                        else ""
                    )
                )
            elif rc:
                item["reason"] = "Release candidate, not a stable release"
            else:
                item["reason"] = None

        # A running build without a version of its own is still placed on the
        # line by the release it declares; the warning is for the case where
        # nothing could place it and therefore no downgrade claim was made.
        if (
            baseline
            and not _version(baseline)
            and baseline != "latest"
            and not _version(policy_baseline)
        ):
            warnings.append(
                "The current release cannot be compared safely; no downgrade claim "
                "was made."
            )
        # Pre-v0.8.0 versioned releases (channel "legacy") are unsupported and
        # never selectable; hide them from Setup and Guided Upgrade entirely.
        releases = sorted(
            (item for item in by_tag.values() if item["channel"] != "legacy"),
            key=self._release_version_sort_key,
            reverse=True,
        )
        releases.sort(key=self._release_channel_sort_key)
        # Development builds are a distinct, always-last group in the same
        # catalogue (never mixed into the versioned sort above).
        development = self._development_release_items()
        if development is None:
            warnings.append(DEVELOPMENT_CATALOGUE_UNREADABLE)
            development = []
        releases.extend(development)
        # A valid locally-built pair is offered as its own explicit Development
        # entry — never merged into or presented as the rolling ``latest`` tag.
        local_item = self._local_release_item()
        if local_item is not None:
            releases.append(local_item)
        # Selectable and proposed are not the same thing. A rollback has to be
        # reachable, but the console never suggests one on its own, and it is
        # the unbounded walk down this list that put an older release in front
        # of an operator in the first place. An upgrade proposes a stable
        # release only: the rolling channel is chosen by hand, or an install
        # that took it once is offered it again with every build. Only a
        # fresh setup without any stable release falls back to it.
        rolling = bool(for_upgrade and self._running_is_rolling())
        stable = next(
            (
                item["tag"]
                for item in releases
                if item["stable"]
                and item["selectable"]
                and item["channel"] == "stable"
                and not (for_upgrade and item["active"])
                and item["upgrade_state"] != ROLLBACK_AVAILABLE
                and not _is_backwards(policy_baseline, item["tag"])
            ),
            None,
        )
        default_release = stable or (
            None
            if for_upgrade
            else next(
                (item["tag"] for item in releases if item["tag"] == "latest" and item["selectable"]),
                None,
            )
        )
        if for_upgrade and remote_available:
            self._remember_check(default_release, checked_at=checked_at)
        return {
            "active_release": active,
            "prepared_release": prepared,
            "latest": "latest",
            "latest_stable": stable,
            "default_release": default_release,
            "running_rolling": rolling,
            "running_build": _build_of(running) if running_known else None,
            "releases": releases,
            "warnings": warnings,
        }

    def _remember_check(self, recommended, *, checked_at=None):
        """Note what the listing proposed, as of when its release list was fetched."""

        record = {
            "version": RELEASE_CHECK_VERSION,
            "checked_at": checked_at or _utc_now(),
            "recommended": recommended,
        }
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(
                str(self.state_dir / RELEASE_CHECK_FILE),
                (json.dumps(record, sort_keys=True) + "\n").encode("utf-8"),
            )
        except OSError:
            pass

    def _read_check(self):
        try:
            record = json.loads((self.state_dir / RELEASE_CHECK_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(record, dict) or record.get("version") != RELEASE_CHECK_VERSION:
            return None
        recommended = record.get("recommended")
        if recommended is not None and not (isinstance(recommended, str) and _version(recommended)):
            return None
        checked_at = record.get("checked_at")
        return {"recommended": recommended, "checked_at": checked_at if isinstance(checked_at, str) else None}

    def known_update(self):
        """The release the last upgrade listing proposed, judged against what is installed now.

        Reads no network: ``state`` is ``available`` while that release is
        newer than the installed one, ``current`` once nothing it proposed is,
        and ``unknown`` before any listing or while the installed release
        cannot be read.
        """

        record = self._read_check()
        if record is None:
            return {"state": "unknown", "running": None, "recommended": None, "checked_at": None}
        try:
            running = self.detect_active_release()
        except Exception:
            running = None
        if not _version(running or ""):
            return {"state": "unknown", "running": running, "recommended": None, "checked_at": record["checked_at"]}
        recommended = record["recommended"]
        newer = bool(recommended) and _version(recommended) > _version(running)
        return {
            "state": "available" if newer else "current",
            "running": running,
            "recommended": recommended if newer else None,
            "checked_at": record["checked_at"],
        }

    def config_template(self):
        tag = self._selected_release_tag()
        if not tag or self._downloaded_by_an_earlier_admin(tag):
            raise ReleaseError("No release resources prepared yet.", 404)
        template_path = self.releases_dir / tag / "config.template.json"
        try:
            template = json.loads(template_path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ReleaseError(
                f"Prepared release {tag} is missing config.template.json.", 500
            ) from exc
        except (OSError, ValueError) as exc:
            raise ReleaseError(
                f"Prepared release {tag} has an invalid config.template.json.", 500
            ) from exc
        if not isinstance(template, dict):
            raise ReleaseError(
                f"Prepared release {tag} has an invalid config.template.json.", 500
            )
        return {
            "tag": tag,
            "template": template,
            "source": str(template_path),
            "docker_image": self._docker_image(tag),
        }

    def prepared_release(self):
        """Return the currently prepared+cached release tag, or ``None``."""

        return self._selected_release(self._cached_manifests())

    def detect_active_release(self):
        """Return the installed release tag, or ``None`` when it is not concrete.

        Resolves the readable installed release through the shared source-of-truth
        order (running container OCI labels → digest-pinned Compose image labels →
        digest-matched known-good → legacy concrete Compose tag). A digest-pinned
        Compose ref no longer loses the installed tag, and a prepared release is
        never treated as installed. ``latest`` and ``stable`` stay non-concrete.
        """

        from admin.installed_release import resolve_installed_release

        installed = resolve_installed_release(
            docker=self._docker,
            compose_ref=self._compose_image_ref(),
            known_good=self._current_known_good(),
            container_name=self._ems_container_name(),
        )
        return installed.tag

    def _ems_container_name(self):
        return resolve_ems_container_name(
            compose_text=self._compose_text(), env=os.environ
        )

    def _compose_files(self):
        """The compose file of the install, as every Admin view finds it.

        ``detect_install_context`` names it: in the Admin container that is the
        install mounted at ``EMS_INSTALL_DIR``, not the image's own ``/app``.
        An explicit ``project_dir`` names it instead.
        """

        if self.project_dir is None:
            return (detect_install_context().compose_path,)
        return tuple(self.project_dir / name for name in ("docker-compose.yml", "compose.yml"))

    def _compose_text(self):
        for path in self._compose_files():
            try:
                return path.read_text(encoding="utf-8")
            except OSError:
                continue
        return ""

    def _current_known_good(self):
        store = self._known_good
        if store is None:
            from admin.known_good import KnownGoodStore

            store = self._known_good = KnownGoodStore(self.state_dir)
        try:
            return store.current()
        except Exception:  # a read-only view must never fail on a bad record
            return None

    def _compose_image_match(self):
        for path in self._compose_files():
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            match = COMPOSE_IMAGE_RE.search(text)
            if match:
                return match
        return None

    def _compose_image_ref(self):
        """Full EMS image ref declared in the compose file (incl. ``latest``)."""

        match = self._compose_image_match()
        return match.group(0) if match else None

    def _running_identity(self):
        """Build identity of the running EMS system, or an all-``None`` identity.

        Prefers the running container's immutable image id (its actual bits, via
        the shared probe) so a moved tag cannot alter it, and falls back to the
        compose-declared image ref when no container is running. Returns an
        all-``None`` :class:`ImageIdentity` when Docker is unavailable or nothing
        can be inspected, which disables identity-based blocking.
        """

        if self._docker is None:
            return ImageIdentity()
        if self._running_identity_memo is not None:
            return self._running_identity_memo
        from admin.installed_release import running_image_ref

        ref = running_image_ref(self._docker, self._ems_container_name())
        if not ref:
            ref = self._compose_image_ref()
        identity = self._identify(ref) if ref else ImageIdentity()
        self._running_identity_memo = identity
        return identity

    def _forget_running_identity(self):
        """Read the running container and every image afresh on the next question.

        Placing the running build asks for its identity several times per
        listing; one ``docker ps`` per listing is the cost, not one per
        question. The memo and the images read by reference are dropped at
        both ends of a listing or a verification, because the container may be
        replaced between two requests -- an executed upgrade followed by a
        verify is exactly that -- a tag may move, a target may be pulled, and
        nothing read for one request may answer the next.
        """

        self._running_identity_memo = None
        self._identity_cache = {}

    def _identify(self, image_ref):
        ref = str(image_ref or "").strip()
        if not ref:
            return ImageIdentity()
        identity = self._identity_cache.get(ref)
        if identity is None:
            identity = identify_image(self._docker, ref)
            self._identity_cache[ref] = identity
        return identity

    def _target_identity(self, tag, pull=None):
        if self._docker is None:
            return ImageIdentity()
        return self._resolve_target_identity(self._docker_image(tag), pull)

    def _resolve_target_identity(self, target_image, pull):
        """Inspect the target image, pulling once via ``pull`` when not local.

        ``pull`` is an optional ``callable(image_ref)`` (a not-local target has
        no build identity to compare, so pulling resolves it). Pull/inspect
        failures degrade to the last known identity rather than raising.
        """

        identity = self._identify(target_image)
        if pull is None or _has_build_identity(identity):
            return identity
        try:
            pull(target_image)
        except Exception:  # a pull failure just leaves the target unverifiable
            return identity
        self._identity_cache.pop(target_image, None)
        return self._identify(target_image)

    def _assess_upgrade(self, tag, running, running_known, baseline, *, pull=None, target=None):
        """Assess moving from the running build to ``tag`` (see ``assess_upgrade``).

        The target image is only inspected when SemVer cannot settle the move (a
        ``latest`` side) and the running build is known, so a normal
        stable->stable listing never shells out to Docker per release. When
        ``pull`` is given, a not-yet-local target is pulled once so its build
        serial/digest can settle the decision instead of defaulting to unknown.
        A ``target`` given is the target's identity as known without Docker
        (the release catalogue's rolling build) and is not inspected again.
        """

        target_version = None if tag == "latest" else _version(tag)
        current_version = _version(baseline) if baseline else None
        need_serial = running_known and (
            current_version is None or target_version is None
        )
        if target is None:
            target = self._target_identity(tag, pull) if need_serial else ImageIdentity()
        return assess_upgrade(
            running,
            target,
            current_version=current_version,
            target_version=target_version,
            target_rolling=tag == "latest",
            target_contains_version=(
                _version(target.contains_release) if target.contains_release else None
            ),
            current_contains_version=(
                _version(running.contains_release) if running.contains_release else None
            ),
        )

    def verify_upgrade_target(self, tag, *, pull=None):
        """Assess the move from the running EMS build to ``tag`` for Guided Upgrade.

        Unlike the release listing this compares against the *running* release
        only (never the prepared target) and, when ``pull`` is given, pulls a
        not-yet-local target so its build identity settles the decision. Returns
        an :class:`~admin.image_identity.UpgradeAssessment`; the caller blocks on
        anything that is not a proven upgrade before making changes.
        """

        tag = _safe_tag(tag)
        self._forget_running_identity()
        try:
            running = self._running_identity()
            running_known = _has_build_identity(running)
            active = self.detect_active_release()
            return self._assess_upgrade(tag, running, running_known, active, pull=pull)
        finally:
            self._forget_running_identity()

    def _fetch_release_page(self, url):
        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "ems-solarflow-admin",
            },
        )
        with self._urlopen(request, timeout=10) as response:
            raw = response.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise ReleasePageTooLarge("the page is larger than 2 MiB")
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, list):
            raise ValueError("GitHub returned an invalid release list")
        return payload

    def _catalogued_releases(self):
        """The release list from the CI-published catalogue and when it was fetched, or ``None``.

        The catalogue answers both questions the upgrade page used to put to
        the GitHub API on every visit -- which releases exist, and whether each
        one's setup resources are present -- from one file read over the content
        CDN, which is not rate limited. ``None`` means the catalogue could not be
        used and the API path decides as before; a failing source never breaks
        the listing. The time is ``None`` for a catalogue fetched just now and
        the cache's time for one a failed fetch fell back to.
        """

        source = self._release_source
        if source is None:
            return None
        try:
            catalogue = source()
        except Exception:
            return None
        if catalogue is None:
            return None
        self._resource_checks["main"] = bool(catalogue["main_resources_present"])
        self._catalogued_latest = catalogue.get("latest")
        self._catalogued_latest_fresh = catalogue.get("cached_at") is None
        releases = []
        for entry in catalogue["releases"]:
            tag = entry["tag"]
            self._resource_checks[tag] = bool(entry["resources_present"])
            releases.append(
                {
                    "tag": tag,
                    "name": entry["name"],
                    "published_at": entry.get("published_at"),
                    "github_prerelease": bool(entry["prerelease"]),
                    "kind": "release",
                }
            )
        return releases, catalogue.get("cached_at")

    def _fetch_release_metadata(self):
        payload = []
        self._release_page_warnings = []
        for page in range(1, GITHUB_RELEASE_PAGES + 1):
            try:
                batch = self._fetch_release_page(f"{GITHUB_RELEASES_URL}&page={page}")
            except ReleasePageTooLarge as exc:
                # Losing one page is not losing the catalogue. It is still a
                # wrong answer if an eligible release was on it, so it is
                # reported rather than absorbed.
                self._release_page_warnings.append(
                    f"release page {page} could not be read ({exc}); "
                    "releases listed on it are missing from this list"
                )
                continue
            payload.extend(batch)
            # A short page is the last page. Asking for the next one anyway
            # spends a request per refresh on a repository that will never
            # answer with anything.
            if len(batch) < GITHUB_RELEASES_PER_PAGE:
                break

        releases = []
        seen = set()
        for entry in payload:
            if not isinstance(entry, dict) or entry.get("draft"):
                continue
            try:
                tag = _safe_tag(entry.get("tag_name"))
            except ReleaseError:
                continue
            # An EMS system build is named by a version. The appliance's own
            # releases are tagged deliberately outside that shape, so this is
            # the line where they stop being offered as one.
            if tag != "latest" and not _version(tag):
                continue
            if tag in seen:
                continue
            seen.add(tag)
            prerelease = bool(entry.get("prerelease"))
            releases.append(
                {
                    "tag": tag,
                    "name": str(entry.get("name") or tag),
                    "published_at": entry.get("published_at"),
                    "github_prerelease": prerelease,
                    "kind": "release",
                }
            )
        return releases

    def _resource_status(self, ref, check_remote):
        if ref in self._resource_checks and self._resource_checks[ref] is not None:
            return self._resource_checks[ref]
        if not check_remote:
            return None
        try:
            status = bool(self._resource_checker(ref))
        except (OSError, ValueError, urllib.error.URLError):
            status = None
        self._resource_checks[ref] = status
        return status

    def _check_remote_resources(self, ref):
        url = (
            f"https://api.github.com/repos/{REPO}/git/trees/"
            f"{quote(ref, safe='')}?recursive=1"
        )
        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "ems-solarflow-admin",
            },
        )
        with self._urlopen(request, timeout=10) as response:
            raw = response.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError("GitHub tree response is too large")
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("tree"), list):
            raise ValueError("GitHub returned an invalid resource tree")
        return resources_present(
            item.get("path")
            for item in payload["tree"]
            if isinstance(item, dict) and item.get("type") == "blob"
        )

    def _development_release_items(self):
        """Return normalized, installable development-build catalogue items.

        Only immutable canonical ``dev-<branch>-<sha>-<run>-<attempt>`` tags whose
        Admin/EMS pair is complete (``installable``) are surfaced; floating
        aliases, incomplete pairs and failed builds are dropped. Reuses the
        canonical dev-tag rules from ``system_build`` (imported lazily to avoid a
        module import cycle). A failing source never breaks the catalogue: it is
        ``None``, which the listing names, not an empty development group.
        """

        source = self._development_source
        if source is None:
            return []
        from admin.system_build import classify_channel, is_immutable_dev_tag

        try:
            raw = source()
            if raw is None:
                return None
            raw = list(raw)
        except Exception:
            return None

        items = []
        seen = set()
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            tag = str(entry.get("tag") or "").strip()
            if not tag or not TAG_PATTERN.fullmatch(tag):
                continue
            if classify_channel(tag) != "development" or not is_immutable_dev_tag(tag):
                continue
            if entry.get("installable") is not True or tag in seen:
                continue
            seen.add(tag)
            revision = str(entry.get("revision") or "") or _development_tag_revision(tag)
            display_name = str(entry.get("display_name") or "").strip() or tag
            items.append(
                {
                    "tag": tag,
                    "name": display_name,
                    "display_name": display_name,
                    "published_at": entry.get("created_at"),
                    "created_at": entry.get("created_at"),
                    "revision": revision or None,
                    "revision_short": revision[:7] if revision else None,
                    "build_id": entry.get("build_id") or tag,
                    "run_id": entry.get("run_id"),
                    "run_attempt": entry.get("run_attempt"),
                    "admin_image": entry.get("admin_image"),
                    "admin_digest": entry.get("admin_digest"),
                    "ems_image": entry.get("ems_image"),
                    "ems_digest": entry.get("ems_digest"),
                    "kind": "development",
                    "channel": "development",
                    "version": None,
                    "stable": False,
                    "prerelease": False,
                    "prepared": False,
                    "active": False,
                    "admin_supported": True,
                    "docker_supported": True,
                    "installable": True,
                    "selectable": True,
                    "upgrade_state": None,
                    "upgrade_warning": None,
                    "reason": None,
                }
            )
        items.sort(key=lambda it: (it.get("created_at") or "", it["tag"]), reverse=True)
        return items

    def development_build(self, tag):
        """Return the complete installable catalogue descriptor for ``tag``.

        Raises when the catalogue cannot be read: that is no answer about
        ``tag``, and ``None`` would say the catalogue does not list it.
        """

        source = self._development_source
        if source is None:
            return None
        entries = source()
        if entries is None:
            raise ReleaseError(DEVELOPMENT_CATALOGUE_UNREADABLE, 503)
        for entry in entries:
            if (
                isinstance(entry, dict)
                and entry.get("tag") == tag
                and entry.get("installable") is True
            ):
                return dict(entry)
        return None

    def _local_release_item(self):
        """Discover a valid locally-built System Build, offered under Development.

        Returns a release item for the local Admin+EMS pair the official local
        launcher builds and tags ``:local``, or ``None`` when no valid local
        pair is present. Resolution inspects only local images and never pulls
        from a registry.
        """

        if self._docker is None:
            return None
        from admin.system_build import SystemBuildResolver

        try:
            build = SystemBuildResolver(docker=self._docker).resolve("local")
        except Exception:
            # Best-effort discovery: an absent local pair or a Docker daemon that
            # raises on inspection must never break the release catalogue.
            return None
        dirty = build.build_id.endswith("-dirty")
        return {
            "tag": "local",
            "name": "local · current checkout",
            "display_name": "local · current checkout",
            "published_at": None,
            "created_at": None,
            "revision": build.revision,
            "revision_short": build.revision[:7],
            "build_id": build.build_id,
            "dirty": dirty,
            "kind": "development",
            "channel": "development",
            "version": None,
            "stable": False,
            "prerelease": False,
            "prepared": False,
            "active": False,
            "admin_supported": True,
            "docker_supported": True,
            "installable": True,
            "selectable": True,
            "upgrade_state": None,
            "upgrade_warning": None,
            "reason": (
                "Local development build from the current checkout"
                + (" with uncommitted changes" if dirty else "")
            ),
        }

    @staticmethod
    def _release_channel_sort_key(item):
        channel_order = {
            "latest": 0,
            "stable": 1,
            "rc": 2,
            "development": 3,
            "legacy": 4,
            "unknown": 5,
        }
        return channel_order.get(item["channel"], 5)

    @staticmethod
    def _release_version_sort_key(item):
        """Order one channel's releases by their full parsed version.

        The prerelease part decides between ``v0.8.0-RC1`` and ``v0.8.0-RC2``
        and places both below ``v0.8.0``, so it must stay in the key. It holds
        strings, which is why the descending order comes from ``reverse`` rather
        than from negating the key.
        """

        return (_version(item["tag"]) or (0, 0, 0, (0,)), item["tag"])

    def _cached_manifests(self):
        manifests = {}
        try:
            directories = list(self.releases_dir.iterdir())
        except OSError:
            return manifests
        for directory in directories:
            if not directory.is_dir() or not TAG_PATTERN.fullmatch(directory.name):
                continue
            try:
                manifest = json.loads(
                    (directory / "manifest.json").read_text(encoding="utf-8")
                )
            except (OSError, ValueError):
                continue
            if (
                isinstance(manifest, dict)
                and manifest.get("tag") == directory.name
                and self._cache_complete(directory.name, manifest)
            ):
                manifests[directory.name] = manifest
        return manifests

    def _cache_complete(self, tag, manifest):
        """Whether ``tag``'s cache holds a complete set of setup resources this Admin installs from.

        Only a cache the embedded import wrote counts (its manifest says
        ``"source": "embedded"``, as every one has since v0.8.0). One the
        release-archive download of an earlier Admin wrote served only the
        releases before v0.8.0 and is not one.
        """

        root = self.releases_dir / tag
        if manifest.get("repo") != REPO:
            return False
        if not all((root / path).is_file() for path in REQUIRED_FILES) or not any(
            path.is_file() for path in (root / "deploy" / "docker").glob("**/*")
        ):
            return False
        try:
            template = json.loads(
                (root / "config.template.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            return False
        if not isinstance(template, dict):
            return False

        return manifest.get("source") == "embedded"

    def _selected_release_tag(self):
        try:
            selected = json.loads(
                (self.state_dir / "selected-release.json").read_text(encoding="utf-8")
            )
            tag = selected.get("tag")
        except (OSError, ValueError, AttributeError):
            return None
        return tag if isinstance(tag, str) and TAG_PATTERN.fullmatch(tag) else None

    def _selected_release(self, cached):
        selected = self._selected_release_tag()
        if selected in cached:
            return selected
        if not cached:
            return None
        return max(cached, key=lambda tag: _version(tag) or (-1,))

    def _downloaded_by_an_earlier_admin(self, tag):
        """Whether ``tag``'s cache names a source other than the embedded import (``_cache_complete``)."""

        try:
            manifest = json.loads((self.releases_dir / tag / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return isinstance(manifest, dict) and manifest.get("source") != "embedded"

    @staticmethod
    def _is_downgrade(active, selected):
        return _blocks_as_downgrade(active, selected)

    def _rolling_baseline(self, known_tags=()):
        """Where a running build without a version of its own stands, or ``None``.

        The running image says so itself when it can: every published image
        declares the newest release it descends from, and that is where a
        rolling ``latest`` or a development build sits on the version line. That
        declaration decides alone — where a build stands and what it may
        install are different questions, and a release too old for this Admin
        to install is still where the build stands. Ranking it against the catalogue instead let
        a release published *after* the running build move the installation into
        a line it is not in, which refused every release of its own line --
        including a patch cut later than the running build -- as a downgrade.

        Only an image that declares nothing falls back to the newest release
        this manager has actually seen -- never a guess: with no catalogue and
        nothing cached there is nothing to compare against, and the listing says
        so by proposing nothing rather than a version it cannot place.
        """

        if not self._running_has_no_version():
            return None
        declared = self._running_identity().contains_release
        if declared and _version(declared):
            return declared
        candidates = [
            tag
            for tag in (*known_tags, *self._newest_seen_tags)
            if _version(tag) and _is_admin_version(tag)
        ]
        return max(candidates, key=_version) if candidates else None

    def _running_is_rolling(self):
        """True when the installed EMS image is the rolling ``latest`` channel.

        Read off the running image's channel label first. A Guided Upgrade pins
        the compose image by digest, so the compose file of a rolling install
        does not end in ``:latest`` -- and reading only the compose tag left such
        an install with no baseline at all, which let every older release pass
        the downgrade guard and put v0.7.0 in front of an operator running a
        v0.8 build. The compose tag remains the answer for an image whose labels
        cannot be read.
        """

        channel = self._running_identity().channel
        if channel:
            return channel == "latest"
        ref = self._compose_image_ref() or ""
        return ref.rsplit(":", 1)[-1] == "latest" if ":" in ref else False

    def _running_has_no_version(self):
        """True for a running image with no SemVer of its own to compare by."""

        channel = self._running_identity().channel
        if channel:
            return channel in ("latest", "development")
        return self._running_is_rolling()

    @staticmethod
    def _docker_image(tag):
        return f"{DOCKER_IMAGE_REPOSITORY}:{tag}"

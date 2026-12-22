# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Bounded local image history for the two images this product owns.

Docker keeps every image it ever pulled, and nothing removes them. On an
appliance that is a slow leak rather than an event: one upgrade adds roughly
180 MB of unique layers per image, so a monthly release cycle fills a 16 GB
card in about two years. A full card does not merely fail the next upgrade --
InfluxDB and the EMS stop being able to write, and the documented recovery is
re-flashing the card.

Two rules keep this from becoming the more expensive problem it replaces.

*Only our own images.* The allowlist below is the whole of what may ever be
removed. A host running this Admin also runs InfluxDB, and a non-appliance
host runs whatever else its owner puts there; an image that cannot be proven
to come from one of these two repositories is never a candidate, including an
untagged one whose origin is no longer readable.

*InfluxDB by its version tags only.* The bundled InfluxDB is not ours, but
its images pile up the same way with each InfluxDB upgrade. Of the
``influxdb`` repository only an image tagged with an InfluxDB 2.x version
(``influxdb:2.7.11``) is a candidate, never one tagged otherwise or not at
all, and each is kept by the reference an InfluxDB record names it by.

*Never the way back.* Keeping the newest N is not by itself safe, because the
rollback target is the build that ran *before*, which is not the same as the
build that was *built* most recently -- a downgrade makes the previous build an
old one. So protection is explicit and passed in by the caller, never inferred
from ordering.
"""

import dataclasses
import json
from pathlib import Path

from admin.admin_update import ADMIN_IMAGE_REPO, EMS_IMAGE_REPO
from ems.influx_image import parse_image

# The complete set of repositories this module may remove from. Anything else
# on the host belongs to somebody else.
MANAGED_REPOSITORIES = (ADMIN_IMAGE_REPO, EMS_IMAGE_REPO)

# Per repository, not per product: an Admin and an EMS image are pulled as a
# pair, so five keeps five switchable System Builds. Development and release
# builds share the budget -- a test appliance churns through development builds
# and would otherwise evict the releases it has to be able to return to.
DEFAULT_KEEP = 5

INFLUXDB_REPOSITORY = "influxdb"


def is_managed(repository) -> bool:
    """Whether this repository is one of the two this product owns."""

    return str(repository or "") in MANAGED_REPOSITORIES


def _candidate(repository, tag):
    """Whether an image of ``repository`` tagged ``tag`` may ever be removed."""

    if is_managed(repository):
        return True
    return repository == INFLUXDB_REPOSITORY and parse_image(f"{INFLUXDB_REPOSITORY}:{tag}") is not None


def _budget(keep, repository):
    """The number of images ``repository`` keeps; 0 keeps every one."""

    value = keep.get(repository, 0) if isinstance(keep, dict) else keep
    return max(int(value), 0)


def plan_removals(images, *, protected_digests=(), keep=DEFAULT_KEEP):
    """Digests that may be removed, per repository, newest kept.

    ``images`` are dicts carrying ``repository``, ``digest`` and ``created``
    (an ISO-8601 string or any sortable value), plus an optional ``aliases``
    list of the other strings that name the same image. Ordering is by
    ``created`` descending, with the digest as a tiebreak so a run is
    reproducible when two images share a timestamp.

    An image is removable only when its repository is managed (or it is an
    InfluxDB image tagged with a 2.x version), its digest is readable, it is
    not protected, and it falls outside the newest ``keep`` of its repository.
    ``keep`` is one number for every repository or one per repository, where a
    repository it does not name, and any named 0, keeps everything; an image
    may also be protected by ``repository:tag``. Returns digests in the order they may be removed, oldest
    first, so a partial run removes the least valuable images.
    """

    protected = {str(d) for d in protected_digests if d}

    by_repository = {}
    identities = {}
    for image in images or ():
        if not isinstance(image, dict):
            continue
        repository = str(image.get("repository") or "")
        digest = str(image.get("digest") or "")
        tag = str(image.get("tag") or "")
        # An image whose origin or identity cannot be read is left alone: it
        # cannot be proven to be ours, and a digest is what removal names.
        if not digest or not _candidate(repository, tag):
            continue
        # One image answers to several strings -- the repo digest a protection
        # record stores, and the local ID a removal names. Under the containerd
        # snapshotter they are the same; under overlay2 they are not, so every
        # identity has to be able to trigger protection.
        aliases = {digest}
        aliases.update(str(alias) for alias in image.get("aliases") or () if alias)
        if tag and tag != "<none>":
            aliases.add(f"{repository}:{tag}")
        identities.setdefault(digest, set()).update(aliases)
        by_repository.setdefault(repository, []).append((image.get("created") or "", digest))

    def _is_protected(digest):
        return bool(identities.get(digest, {digest}) & protected)

    removable = []
    for repository in sorted(by_repository):
        budget = _budget(keep, repository)
        if budget == 0:
            continue
        entries = sorted(
            by_repository[repository], key=lambda item: (str(item[0]), item[1]), reverse=True
        )
        # Protected images are counted against the budget before anything else.
        # Counting them where they happen to fall in the ordering would let a
        # pinned *old* build raise the real budget above the configured number,
        # because by then the newest ones have already filled it.
        protected_here = {
            digest for _created, digest in entries if _is_protected(digest)
        }
        kept = len(protected_here)
        seen = set()
        for created, digest in entries:
            if digest in seen:
                continue
            seen.add(digest)
            if _is_protected(digest):
                continue
            if kept < budget:
                kept += 1
                continue
            removable.append((str(created), digest))

    removable.sort()
    return [digest for _created, digest in removable]


class ProtectionUnreadable(Exception):
    """A store that can name a protected image could not be read."""


PREVIOUS_BUILD_FILE = "previous-known-good.json"


class PreviousBuildStore:
    """The digests of the build that ran before the known-good one, beside the known-good record.

    That build is the first way back and no other store keeps it once a newer
    one is known good, so a cleanup before the next update reads it here.
    """

    def __init__(self, path):
        self.path = Path(path)

    def read(self):
        """The digests, ``None`` when nothing was recorded yet; ProtectionUnreadable when they cannot be read."""

        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ProtectionUnreadable(f"{self.path} cannot be read: {exc}") from exc
        digests = data.get("digests") if isinstance(data, dict) else None
        if not isinstance(digests, list) or not all(isinstance(item, str) for item in digests):
            raise ProtectionUnreadable(f"{self.path} names no digests")
        return set(digests)

    def forget(self):
        """Drop the record, so a cleanup before an update removes nothing until the next one is written."""

        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            pass

    def write(self, digests):
        from ems.file_io import atomic_write_bytes

        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"digests": sorted(str(item) for item in digests if item)}, indent=2) + "\n"
        atomic_write_bytes(str(self.path), payload.encode("utf-8"))


def _digests_in(payload):
    """Every ``*_digest`` value reachable in a record, however it is shaped."""

    found = set()
    if payload is None:
        return found
    if dataclasses.is_dataclass(payload) and not isinstance(payload, type):
        payload = dataclasses.asdict(payload)
    if isinstance(payload, dict):
        items = payload.items()
    else:
        items = (
            (name, getattr(payload, name, None))
            for name in ("admin_digest", "ems_digest", "selected_ems_build")
        )
    for name, value in items:
        if isinstance(value, dict):
            found |= _digests_in(value)
        elif str(name).endswith("digest") and value:
            found.add(str(value))
    return found


class ImageRetentionService:
    """Keep the local image history bounded without removing a way back.

    Runs at install time rather than on a timer. Only then is it known which
    build is running, which one the rollback target is, and which one a pending
    transition still needs; a timer would have to reconstruct all three and
    could delete an image an upgrade in flight had just pulled.

    Fail-closed: if a store that can name a protected image cannot be read, the
    run removes nothing. Reclaiming disk is worth less than a way back.

    ``settings`` (the Cleanup feature's, read at each run) says how many builds
    and InfluxDB images stay, and switches the run off; without it ``keep``
    builds stay and InfluxDB is left alone. InfluxDB images are taken only
    with ``influxdb_protected``, which names the references that must stay
    (the image the compose file runs, those an InfluxDB upgrade record names)
    and raises when it cannot; then InfluxDB is left alone and the builds are
    still cleaned up.
    """

    def __init__(self, *, docker, known_good_store=None, transition_store=None,
                 keep=DEFAULT_KEEP, on_event=None, settings=None, influxdb_protected=None):
        self._docker = docker
        self._known_good = known_good_store
        self._transitions = transition_store
        self._keep = keep
        self._on_event = on_event
        self._settings = settings
        self._influxdb_protected = influxdb_protected

    def protected_digests(self):
        """Every digest that must survive. Raises if a source is unreadable."""

        protected = set()
        for source in (self._known_good, self._transitions):
            if source is None:
                continue
            reader = getattr(source, "current", None) or getattr(source, "read", None)
            if not callable(reader):
                continue
            try:
                protected |= _digests_in(reader())
            except Exception as exc:  # noqa: BLE001 - any failure is fail-closed
                raise ProtectionUnreadable(str(exc)) from exc
        return protected

    def run(self, *, also_protected=()):
        """Remove superseded images. Never raises; reports what it did.

        ``also_protected`` names images no store records any more but that are
        still a way back, such as the build that ran just before an upgrade.
        """

        result = {"removed": [], "kept_protected": 0, "skipped": None}
        settings = self._settings() if callable(self._settings) else None
        if settings is not None and not settings.enabled:
            result["skipped"] = "cleanup_off"
            self._emit(result)
            return result
        try:
            protected = self.protected_digests() | {str(d) for d in also_protected if d}
        except ProtectionUnreadable as exc:
            result["skipped"] = f"protection_unreadable: {exc}"
            self._emit(result)
            return result
        builds = self._keep if settings is None else settings.keep_builds
        keep = {repository: builds for repository in MANAGED_REPOSITORIES}
        repositories = list(MANAGED_REPOSITORIES)
        if settings is not None and settings.keep_influxdb_images and callable(self._influxdb_protected):
            try:
                protected |= {str(ref) for ref in self._influxdb_protected() if ref}
            except Exception as exc:  # noqa: BLE001 - InfluxDB is left alone, the builds are not
                result["influxdb_skipped"] = f"protection_unreadable: {exc}"
            else:
                keep[INFLUXDB_REPOSITORY] = settings.keep_influxdb_images
                repositories.append(INFLUXDB_REPOSITORY)
        result["kept_protected"] = len(protected)

        images = []
        for repository in repositories:
            try:
                images.extend(self._docker.list_images(repository) or [])
            except Exception as exc:  # noqa: BLE001 - listing is best-effort
                result["skipped"] = f"listing_failed: {exc}"
                self._emit(result)
                return result

        for digest in plan_removals(images, protected_digests=protected, keep=keep):
            try:
                if self._docker.remove_image(digest):
                    result["removed"].append(digest)
            except Exception:  # noqa: BLE001 - a cleanup never fails the upgrade
                break
        self._emit(result)
        return result

    def _emit(self, result):
        if callable(self._on_event):
            try:
                self._on_event(result)
            except Exception:  # noqa: BLE001 - reporting never fails the upgrade
                pass

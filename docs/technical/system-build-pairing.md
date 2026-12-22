# Paired Admin/EMS system builds

The Admin Console and the EMS controller ship as **two images** but are supported
as **one system build**. A managed Docker installation selects a single system
build; that selection fixes both the Admin image and the EMS image, their Git
revision, build id, release channel and the Setup resources embedded in the Admin
image. Admin must align itself to the selected build **before** it installs or
upgrades EMS.

This supersedes the previous "loose" compatibility model where any Admin image
could drive any EMS release.

## What a system build is

A user selects one build tag, e.g.:

```text
v0.8.0
v0.8.0-RC1
latest                                   (bootstrap / rolling only)
dev-feature-zendure-mqtt-device-support-c05292c331-f7265fc-123456789-1 (immutable dev build)
local                                    (source checkout; build id records clean/dirty state)
```

The browser only ever sends a **tag**. Both image repositories are fixed
server-side and can never be supplied by the browser:

```text
ghcr.io/basecubedev/ems-solarflow-admin          (Admin)
ghcr.io/basecubedev/ems-solarflow-api-control    (EMS)
```

### Pair identity

Admin and EMS are the same system build only when these OCI labels match on both
images:

```text
org.opencontainers.image.version      (canonical selected tag)
org.opencontainers.image.revision     (git revision)
de.basecubedev.ems.build_id           (paired build id)
de.basecubedev.ems.channel            (release channel)
de.basecubedev.ems.release_tag        (canonical selected tag)
```

The version and release-tag labels must equal the selected canonical tag for
stable, RC, `latest`, development and local builds. Digests are **not** required
to be equal — Admin and EMS are separate images. `build_serial` (a GitHub run
number) is **not** used as pair identity or as a global version order.

### Ordering a development build

A development tag carries no version, so there is nothing for SemVer to compare
and a run number is not a substitute: development builds are numbered by
`docker-feature-publish.yml` and releases by `docker-publish.yml`, two counters
that never meet. A development image therefore declares the newest `v*` tag it
descends from:

```text
de.basecubedev.ems.contains_release   (newest v* release this build contains)
```

Every published image carries it, releases included: a tagged release names
itself, and a `latest` build names the release it was built past — the only
version a rolling image can state. That matters on the running side too, because
an installation that has followed `latest` for months could otherwise say
nothing but "latest" and a commit hash.

`assess_upgrade` uses it only where a build serial cannot help: when exactly
one side is a development build, the two serials count runs of different
workflows. Only then. Two development builds, or `latest` against a release,
are ordered by their serials, which do come from one counter — inside a counter
the declared release is the same on both sides and separates nothing, so where
a serial is missing there the direction is simply unknown.

The serial says which of two builds is older; it does not say whether they
share a release line, and it may not decide the move on its own. Where both
sides declare the same `major.minor`, a lower serial is a rollback rather than
a refusal — going back to yesterday's experimental build of the same branch is
the same move as undoing a patch. For development builds the line is the
branch as well: two branches built past the same release declare the same
`major.minor` and are numbered by the same counter, and only the branch in the
immutable `dev-<branch>-…` tag tells them apart, so a lower serial is a
rollback inside one branch and a refusal across two. Where the declarations
differ by line, either side declares nothing, or a development build cannot
name its branch, a lower serial stays blocked.

Across that boundary -- and for a rolling `latest` moving to a release, which a
serial could only call "older" -- each side states the version it can, its own
SemVer or the release it declares, and those are read with one policy — the same the release
channels already use. A lower target inside the running `major.minor` is a
rollback: selectable, and named as one rather than offered as an upgrade.
Anything lower across a minor or major boundary is blocked. Equality is the one
place the two kinds of target differ: a development build declaring the running
release sits on top of it, so moving there is an upgrade, while moving to the
release itself drops those commits and is a rollback — which is why a
development build is never a one-way door. A running image that has a SemVer of
its own keeps it; the label only answers for a side that has no version to
give.

The same label places a *running* image that has no version of its own. A
rolling `latest` or a development build installed by Guided Upgrade is pinned by
digest, so its compose file carries no `:latest` tag to read the channel from;
the Admin reads the channel and the declared release off the running image
instead, and the compose tag is only the answer for an image whose labels cannot
be read. Without that, such an install had no baseline on the version line at
all, and every older release passed the downgrade guard.

That declaration decides the placement alone. Ranking it against the catalogue
instead — taking the newest tag either could name — moved an installation into
a line it is not in as soon as a release above it was cut: an installation
running `latest` built past v0.8.4 then had the whole 0.8 line refused as a
downgrade, v0.8.4 itself included, and so was a v0.8.7 published afterwards
that is newer than the running build by every other measure. Only an image that
declares nothing falls back to the newest release the console has seen.

The label is restricted to the `v*` namespace because this repository also tags
appliance images and Manager releases, and an unrestricted `git describe` would
name one of those. A tag from outside that namespace parses as no version at
all, so it decides nothing rather than deciding wrongly.

An image built before the label existed does not carry it. Nothing then proves
the direction, and a run number must not stand in for one, so the move is
refused as `identity_unknown` — in the listing and in Guided Upgrade alike.
`decide_upgrade_direction` used to ask for an unverified pass on every
development target, which existed only because such a target could not be
judged at all. It can be now, and a move nothing can prove is refused rather
than carried through on a warning.

Resolution and validation live in [`admin/system_build.py`](../../admin/system_build.py)
(`SystemBuild`, `SystemBuildResolver`, `decide_alignment`). A pair that fails
validation raises `system_build_mismatch`; the resolver never downloads or
installs any Setup resource before resolution succeeds.

### Tag policy

| Channel | Example | Installable? |
| --- | --- | --- |
| stable | `v0.8.0` | yes, must match `release_tag` |
| rc | `v0.8.0-RC1` | yes, must match `release_tag` |
| latest | `latest` | bootstrap / rolling only |
| dev (immutable) | `dev-<branch-slug>-<ref-hash>-<short-sha>-<run-id>-<attempt>` | yes |
| dev (floating alias) | `dev-<branch-slug>-<ref-hash>` | **rejected** (`system_build_dev_floating`) |
| local | `local` | local builds only |

Canonical development tags include the workflow attempt. A workflow retry that
runs the publish job again for the same commit therefore produces a new
`dev-<branch-slug>-<ref-hash>-<short-sha>-<run-id>-<attempt>` tag and cannot
overwrite the meaning of an earlier canonical install target. The attempt is
the one that published the images: re-running only the failed jobs after a
successful publish keeps the publish job and its tag, so the canary's and the
catalogue's entry carry the publish job's `run_attempt`, not the re-run's; the
Admin lists an entry only when its `run_attempt` is the tag's last part. The
stable hash of the full, unsanitized branch ref also prevents cleanup for `feature/foo`
from matching `feature/foo-bar` or a different ref with the same truncated
slug. The floating development alias may stay published for convenience but is
not an install target.
The shorter conceptual form
`dev-<branch>-<short-sha>-<run-id>-<attempt>` refers to the same contract; the
publisher expands `<branch>` into the sanitized slug plus its collision-safe
ref hash.

### Build ID formats

Every consumer uses the same validated build-ID contract. Published stable and
release-candidate builds include their tag, revision and CI run identity (for
example, a build beginning `v0.8.0-…` or `v0.8.0-RC1-…`). Development builds
use their full canonical immutable tag as the build ID. A local clean checkout
uses `local-<short-sha>`; local changes use the explicit
`local-<short-sha>-dirty` suffix. Local metadata is derived from Git and does
not require GitHub Actions variables.

`deploy/admin/start-admin-setup.sh` builds the Admin and EMS images from that
same local identity. It tags them as the fixed server-side repositories with
`:local`, then starts the Admin Compose service. Consequently the embedded
descriptors name images that actually exist in the local Docker cache; resolving
`local` never pulls from a registry.

A bootstrap Admin may run from `latest`, while Setup persists the concrete
stable, RC or immutable development build selected by the user. If `latest` is
explicitly selected as a rolling build, its exact revision, build ID and image
digests are still persisted and health checked; the tag itself remains floating
and is never presented as an immutable development target.

## Two dimensions of alignment

Alignment is only complete when **both** hold:

1. **Runtime content** — the running Admin image digest matches the selected
   build's Admin digest.
2. **Persistent Compose reference** — the image ref written in
   `docker-compose.admin.yml` / `.env.admin` pins the canonical selected build.

`admin:latest` whose digest currently equals `v0.8.0` is **not** fully aligned
while the Compose file still says `latest`: the next pull/recreate could silently
move Admin to another version. `decide_alignment` returns:

```text
aligned                    running content + persistent ref both match
retag_required             running content matches, persistent ref is stale
admin_recreate_required    local target image present, container needs recreate
admin_update_required      running content differs; pull + recreate needed
system_build_mismatch      the pair itself is invalid
```

## The alignment sequence

One orchestration service, [`admin/system_alignment.py`](../../admin/system_alignment.py)
(`SystemAlignmentService`), runs for every mode — `automated_setup`,
`fresh_install`, `guided_upgrade`, `align_existing_install` — so HTTP routes never
re-implement it:

```text
01 Select system build
02 Validate image pair          SystemBuildResolver
03 Align Admin                  persist single-use transition + hardened updater
04 Reconnect                    browser reconnects to the new Admin
05 Verify resources             EmbeddedReleaseResources (embedded, hash-verified)
06 Install or upgrade EMS       only after Admin is aligned
07 Verify system                health checks -> known-good
08 Bound the image history     remove superseded images, never a way back
```

No config write, Compose deployment or EMS start happens before Admin alignment
and embedded-resource verification advances the operation to
`resources_verified`. The `resources_verified` gate is reached before any config
or Compose write is permitted.

### Staged transition record

Admin realignment persists a bounded-TTL, single-use transition record
(`pending-transition.json`, schema `state_version: 2`; see
[`admin/admin_update.py`](../../admin/admin_update.py) `TransitionRecord` /
`PendingTransitionStore`). Its explicit stages are:

```text
admin_update_pending
admin_reconnect_pending
admin_aligned
resources_verified
ems_operation_pending
ems_operation_running
healthcheck_pending
completed
failed_recoverable
cancelled
```

The record:

- has a bounded TTL that every durable step renews, so it bounds inaction
  rather than duration: an operation that keeps taking steps stays alive, while
  one that stops is escapable within a window of its last step. The window is
  the one the record was created with and stays that size on every renewal —
  it is read from the record's last write to its deadline, never from its
  creation, so a deadline that was moved once is not read as a longer window
  by the next step. Renewal stops at the deadline: once it has passed, a step
  that finally lands writes its stage and leaves the deadline where it is,
  because expiry is what opens the abandon on a stage that refuses one and a
  late step must not close it again. An expired
  record refuses every forward path (resume, claim, restart). TTL expiry does
  not prove the operation's mutating worker stopped, so the abandon escape is
  gated on live worker state, not the clock:
  a single `OperationCoordinator` owns worker ownership and abandonment
  atomically — Guided Upgrade and deployment workers claim it before mutating
  and release it when they stop, and an abandon proves no matching worker is
  active, blocks any future claim, and only then commits the durable cancel
  under one lock (so a worker can never register between "proven inactive" and
  cancellation). `status()` reports `worker_active` and `worker_status_available`
  and only offers the abandon escape once the worker is proven gone; a live
  worker returns `transition_worker_active` and an unverifiable worker state
  fails closed with `transition_worker_status_unavailable`. A missing or
  invalid liveness probe is itself an unverifiable state (`worker_active`
  null, `worker_status_available` false, no cancel), and every production
  status response — the dedicated endpoint, job polls, start accepts and
  transition-in-progress rejections — reads through one server helper that
  always injects the coordinator probe, so no route can report a live worker
  as inactive. After an Admin restart the in-memory coordinator is empty: the
  probe answers "proven inactive", so an expired orphan holds no claim and
  stays escapable;
- rejects unknown `state_version`, malformed records and a tampered
  `build_id`/`admin_digest`;
- rejects resuming against a **different** running Admin build;
- keeps reconnect polling and same-stage resume idempotent;
- uses a cross-process file lock and durable claims for Admin update, embedded
  resource import and EMS work so those mutations cannot execute twice;
- cannot be silently overwritten while an active transition is in progress;
  the operator-visible cancel is the only action that frees the store for a
  new operation.

Two mutations own a stage and both have to be proven gone before that stage may
be abandoned, because neither is visible to the same observer.
`OperationCoordinator` answers for workers in this process. The Admin
replacement is not one of them — it runs in its own container — so
`admin_reconnect_pending` refuses cancellation on its own, and
`admin_replacement_activity` (the sidecar container's state) is what can still
release it — together with the running Admin's identity, because the sidecar
exits after a successful swap as well and its absence alone would offer to
abandon an upgrade that is one step from done. A sidecar proven gone whose
Admin is *not* the one it was to install opens the stage immediately; an active,
unprovable or unobservable replacement keeps it shut. Both halves are proofs:
the identity read degrades to an unreadable identity whenever Docker declines
to answer, and an Admin that could not be read is unverifiable rather than a
different build, so only a verified mismatch opens the stage and everything
else waits for the deadline. Without that, a sidecar killed outright, by a
power cut, an OOM kill or a reboot mid-pull, wrote no failure and left every
further build operation blocked until the deadline.
`status()` reports the verdict as `replacement_active` (`true`, `false`, or
`null` for unprovable) next to `worker_active`, and the console drops the
reconnect wait and offers the abandon only on `false`.

Two things keep that proof honest. The stage is durable before the sidecar
exists, so while this process is still starting one — the dispatch coordinator
holds the attempt — an absent container proves nothing and the verdict stays
`null`. And the proof is read before the store's lock, so it names the sidecar
claim (`admin_update_claimed_at`) it was read against; a sidecar that claims
in between is the mutation the stage protects, and the store refuses a proof
whose claim has moved with `mutation_in_progress`. A replacement that runs as
a thread in this process (`EMS_ADMIN_UPDATE_LOCAL_WORKER`, development only)
has no container to find and is reported as unprovable.

A replaced Admin continues the Guided Upgrade that installed it. The durable
transition already carries the operator's confirmation, and the replacement
Admin is the only party that can prove its own identity matches the target, so
the entry point runs the same continuation the browser's resume calls — off the
serving threads, and only for a Guided Upgrade. Waiting for a page load instead
left a completed Admin swap sitting at `admin_reconnect_pending` until its
deadline whenever the console had been closed.

Admin reconnect only advances to `admin_aligned`; resource verification,
EMS execution and health checks remain pending. The operation becomes
`completed` only after health checks pass and known-good is persisted.

### Hardened updater

The Admin self-update sidecar (see [`admin/admin_update.py`](../../admin/admin_update.py)
`AdminUpdateLauncher` and [`admin/update_apply.py`](../../admin/update_apply.py)):

- runs with the same host permissions as the normal Admin container
  (`--user PUID:PGID`, `--group-add DOCKER_GID`), failing before launch on
  missing/invalid permission metadata;
- runs from the **current** Admin build, not the target tag, so it understands
  the pending-state format it was handed and never executes a stale cached
  target;
- pulls the target image **before** touching any persistent file;
- verifies that the pulled image digest still equals the digest resolved into
  the transition before rewriting Compose (a moved tag fails recoverably);
- writes Compose/Env inside a byte-for-byte transaction — a failed
  recreate/verify restores the original bytes exactly (removing files that did
  not exist before) and reports any rollback failure with the affected paths
  (never secret env contents).

## Embedded Setup resources

The Admin image bundles `/app/release-resources/` with `config.template.json`,
`docker-compose.example.yml`, `install-docker.sh`, `install-docker.ps1`,
`deploy/docker/`, plus `system-build.json` and `resource-manifest.json` (generated
at image build time, see [`scripts/generate_release_resources.py`](../../scripts/generate_release_resources.py)).

[`admin/embedded_resources.py`](../../admin/embedded_resources.py)
(`EmbeddedReleaseResources`) verifies the bundle against the running Admin build
and every file hash, rejects path traversal / symlink escapes, and imports the
verified files into the existing `ReleaseManager` cache — so Fresh/Automated Setup
work with **no GitHub access** once Admin is aligned. A cached release is trusted
only when its manifest matches the canonical tag, revision, build id and file
hashes; a tag-named directory alone is never trusted (`system_build_resources_invalid`).

## Running, selected and known-good state

These are distinct states and a selected/downloaded build never becomes the
installed baseline automatically:

```text
selected -> resolved -> Admin aligned -> EMS deployed -> health checked -> known good
```

Known-good ([`admin/known_good.py`](../../admin/known_good.py) `KnownGoodStore`) is
written only after Admin and EMS are verified and health checks pass. That holds
for the record a status read takes from the running pair too
(`SystemAlignmentService.reconcile_known_good`): it is written only once the EMS
passes the health check an upgrade requires (`validate_system_health_result` over
the EMS diagnosis), which [`admin/running_pair_health.py`](../../admin/running_pair_health.py)
runs in the background so the status read never waits for it. A check that passes
records its pair when it ends, through the same rules, if that pair still runs and
the record is still the one the read found; see
[Admin maintenance](../user/admin-maintenance.md).

### Bounded local image history

Docker keeps every image it ever pulled. One upgrade adds roughly 180 MB of
unique layers per image, so an appliance on a 16 GB card fills up in about two
years of monthly releases — and a full card stops InfluxDB and the EMS from
writing, whose documented recovery is re-flashing.

[`admin/image_retention.py`](../../admin/image_retention.py) keeps the newest
**five per repository** by default, development and release builds sharing one
budget; the Cleanup feature (`cleanup.keep_builds`, see
[configuration](configuration.md#cleanup)) sets the number, 0 keeps every
build, and `cleanup.enabled: false` stops the run. It
runs at install time rather than on a timer, immediately **after** the
known-good write: only then is it visible which build is running, which is the
rollback target, and which a pending transition still needs. A timer would have
to reconstruct all three and could delete an image an upgrade in flight had
just pulled.

Two bounds make it safe to run unattended:

- **Only the two product repositories, and InfluxDB by version.**
  `MANAGED_REPOSITORIES` is what may be removed of the product. An image that
  cannot be proven to come from one of them — a foreign image, or a locally
  built one named without a registry — is never a candidate. Missing an image
  costs disk space; removing somebody else's costs their data. The one
  exception is the bundled InfluxDB, whose images pile up with each InfluxDB
  upgrade: an `influxdb` image tagged with a 2.x version (`influxdb:2.7.11`)
  is a candidate, of which `cleanup.keep_influxdb_images` stay (2 by default),
  never one tagged otherwise or untagged. The image `docker-compose.yml` runs,
  both images an InfluxDB upgrade record names (its way back) and the image
  this Admin ships always stay; when the compose file or that record cannot
  be read, InfluxDB is left alone and the builds are still cleaned up.
- **Never the way back.** Protected digests come from known-good, the pending
  transition and, for the build that ran before the known-good one, the
  `previous-known-good.json` written beside the known-good record; they are
  counted against the budget first. The cleanup before an update removes
  nothing while that file is missing or unreadable. Ordering alone would not
  do: a downgrade makes the rollback target an *old* image. `docker rmi` also
  runs without `--force`, so Docker itself refuses an image still in use.

A retention run never fails an upgrade: an unreadable protection source or a
failed listing removes nothing, and no path out of it raises.

### Installed release authority

The installed EMS release is resolved by
[`admin/installed_release.py`](../../admin/installed_release.py)
(`resolve_installed_release`) in a strict source-of-truth order:

```text
running EMS container (immutable image identity)
  -> identified   : that release is the installed baseline
  -> unidentified : installed release is UNKNOWN (stop; no fallback)
no running EMS container (absent / stopped / Docker unavailable)
  -> digest-pinned Compose image OCI labels
  -> digest-matching known-good record
  -> legacy concrete Compose tag
  -> unknown
```

A **running** EMS container is authoritative. Its identity is read from the
immutable image id (`docker container inspect .Image`), so a tag that was moved
after the container started cannot change the perceived running release. When
that running identity cannot be established (a digest-pinned image whose build
labels are missing, or an image that cannot be inspected), the installed release
is **unknown** — the Compose image and the known-good record are **not** allowed
to stand in for the actual running bits. Compose and known-good act as fallbacks
only when no EMS container is running. `resolve_installed_release` records which
source proved the release (`running_container`, `running_container_unknown`,
`compose_image`, `known_good`, `legacy_compose`, `unknown`), and
[`admin/releases.py`](../../admin/releases.py) `ReleaseManager` and the
Maintenance Overview both consume this single helper (and the shared
`admin/container_names.py` EMS container-name precedence) so they cannot disagree.

## Selecting a build vs verifying it

Selecting a System Build in the selector is **side-effect free**: it shows the
local catalogue preview (tag, channel, revision, build id) and nothing else.
Browsing several builds contacts neither the container registry nor Docker, so it
never consumes GitHub Container Registry (GHCR) requests and cannot hit a pull
rate limit.

The full verification — resolving the pair, **downloading or reusing** the Admin
and EMS images, and checking their OCI identity — runs only on the explicit
**Verify the System Build** action (step 01 of the guided setup).
That single action:

- pulls each **missing** image at most once. An exact digest-pinned image already
  present locally is reused after a local inspection, without a pull. A mutable
  tag (`latest`, a moving channel alias) is resolved to a digest exactly once for
  the operation, and that resolved digest is then fixed — later actions never
  silently refresh it;
- records the verified, digest-pinned pair server-side. **Continue** and **Update
  the Admin console**, a normal re-render, and a short reconnect resume that verified
  result instead of pulling or re-verifying the same build. Concurrent
  verification requests for the same build coalesce into one resolver operation;
- is invalidated by any change to the selection — tag, expected image reference,
  digest, revision, build id or channel — so a stale verification can never
  authorize a different build. Changing the selected build requires a new Verify.

A verification is reused only while the full selection fingerprint still matches;
none of the pair-identity, revision, build-id, channel, digest or embedded
resource checks above are skipped or relaxed by reuse. This is implemented by
[`admin/system_build.py`](../../admin/system_build.py) `CachingBuildResolver`
wrapping `SystemBuildResolver`, and by the durable transition record; see
`docs/user/admin-setup.md` for the operator-facing wording and
`docs/technical/troubleshooting-reference.md` for the GHCR rate-limit guidance.

**The guided setup and the Guided Upgrade use the same model.** The version
list on the Admin's **Updates** page is likewise a local preview only; choosing
a version there (**Update to …** or **Choose**) is the verification and
resolves through the same `CachingBuildResolver`, so the Guided Upgrade
execute (`_handle_maintenance_upgrade_execute` → `SystemAlignmentService.resolve`)
and a reconnect resume reuse the verified, digest-pinned pair instead of pulling
again. `validate_upgrade_target` returns the same `selection_fingerprint` so the
upgrade plan is bound to the exact resolved pair; the Guided Upgrade preflight
(current-state, Zendure MQTT migration, backup readiness) is an
*installation-specific* check that runs in addition to — never instead of —
System Build verification, and both must succeed before the update starts.

Execute **requires** the verified `selection_fingerprint` and enforces it before
anything else. `_handle_maintenance_upgrade_execute` re-resolves the target,
recomputes the fingerprint through the shared
`SystemAlignmentService.selection_fingerprint` helper, and rejects a missing
(`system_build_verification_required`) or changed
(`system_build_verification_stale`) fingerprint with HTTP 409 **before** any
preflight, backup, migration, Compose write, deployment, or transition. It then
asks `SystemAlignmentService.upgrade_direction` — the one verdict validation
also reports — and refuses a move that is not allowed with
`upgrade_direction_blocked` (the verdict's `reason` and `upgrade_state` in the
body), or one that cannot be decided because the installed EMS identity could
not be read with `upgrade_direction_unavailable`; both are HTTP 409, both
happen before the preflight, and validation answers the undecidable case with
the same code rather than reporting the build as older. The verdict reads the
*installed* EMS build — the image the EMS container was created from, running
or stopped — because a crashed EMS is exactly the one an operator has to
reinstall; the live identity that recovery and the known-good record rely on
stays the running container's. Because
the resolver can re-resolve a mutable tag to a different digest between Verify and
Upgrade, this is what guarantees the executed pair is exactly the one the operator
verified: if a re-resolve occurs and the identity (digests, revision, build id, or
channel) changed, execution is rejected and re-verification is required. A cached
("prepared") release directory is only downloaded resources; it never counts as
System Build verification and never enables the update on its own.

## Runtime identity is the verified digest, not the tag

The release tag (`v0.8.0`, `latest`, an `-RC` or a `dev-…` alias) identifies the
selected System Build and stays the user-facing, catalogue, upgrade-history,
Known-Good and release-resource identity. After verification it is **display
metadata only**. The EMS image that Docker pulls and that Compose persists is the
exact verified digest:

```text
Release:        v0.8.0                 (target_release — release resources, UI)
Runtime image:  ghcr.io/basecubedev/ems-solarflow-api-control@sha256:…  (deployed)
```

`GuidedUpgradeExecutor` builds the runtime reference once via the shared
[`digest_pinned_ref`](../../admin/system_build.py) helper
(`repository@sha256:<ems_digest>`, tag stripped, registry host port preserved,
official repository required) and uses it for the pull, the post-pull digest
check and the Compose `image:` line. Because the deploy is by digest:

- a registry tag moved **after** verification (while the resolver cache still
  holds the verified pair) cannot change the installed image — the cache returns
  the verified digest and the executor deploys it;
- a tag moved **after** the execute-time fingerprint comparison cannot change the
  pull — the pull is by digest, not by tag;
- a later `pull`/recreate/recovery cannot drift to a newer image behind the old
  tag, because the persisted Compose ref is the digest, not the tag.

Execute **ensures the exact verified image is locally available** rather than
always contacting the registry: verification already pulled the EMS image, so an
exact `repository@sha256:<digest>` already present locally is reused with **zero**
registry requests (the `pull_image` step is recorded as skipped, "Verified image
already available locally."). Only a **missing** digest is pulled by digest and
then inspected. A matching mutable tag is never accepted as local proof, and a
local image whose content digest differs is never reused. This keeps the mandatory
deploy semantics — Compose is still digest-pinned and EMS is still recreated —
while removing redundant GHCR pulls (and the associated rate-limit pressure) for
an already-verified image. When the digest is absent and its pull is rate-limited,
the run fails closed (no Compose write, no recreate) and the verified target stays
retryable.

After a pull the executor inspects the pulled reference and requires the actual
content digest to equal the verified digest; a mismatch fails closed with a typed
`target_digest_mismatch` result **before** Compose is updated, the EMS container
is recreated, or the build is marked Known-Good. A matching tag is never accepted
as proof. This mirrors the Admin updater's own expected-digest check after its
final pull.

### Recovering the installed release from a digest-pinned Compose

Because the persisted Compose ref carries no readable tag, the installed release
is recovered through one shared helper
([`admin/installed_release.py`](../../admin/installed_release.py)), used by both
`ReleaseManager` and the Maintenance Overview so they cannot disagree. The
source-of-truth order is:

1. the **running** EMS container's OCI labels (inspected by its immutable image
   ID, never the mutable `docker ps` string) — `release_tag`, then `version`;
2. the **digest-pinned Compose image**'s OCI labels, when that exact ref is
   locally inspectable;
3. a **known-good** record whose `ems_digest` equals the Compose digest;
4. a **legacy concrete Compose tag** (`repository:v0.7.0`);
5. otherwise **unknown**.

A release tag is never derived from the digest text, `latest` stays non-concrete,
and a **prepared** (downloaded, not installed) release never becomes the installed
baseline: the release catalogue's `active_release`, the `active` flags and the
downgrade baseline all use the installed release, so preparing a newer build can
no longer make a genuine forward upgrade look like a downgrade. Release resources
stay keyed by `target_release` (`releases/<tag>`), never by the digest.

A resume after the Admin container is replaced reconstructs the runtime reference
from the durable transition record (which pins the verified `ems_digest`), never
from a fresh resolve of the mutable tag — the replacement Admin's resolver cache
is empty, so re-resolving could otherwise pick up a moved digest.

## Partial transitions

A transition where Admin is on the target build but EMS is still the old build is
allowed only temporarily. While mismatched, the UI shows an upgrade-pending state
and only allows: resume the EMS upgrade, return Admin to the running EMS build,
read-only diagnostics and support bundle. Unrelated mutating Maintenance actions
are blocked until resolved (`SystemAlignmentService.is_transition_pending()`).

An embedded-resource, EMS deployment or health-check failure moves the operation
to `failed_recoverable`, retaining the target Admin identity, the previous
known-good/running EMS identity, the failed stage and its safe resume stage.
Resume retries from that committed stage. **Go back to the version that runs**
(`return-to-running-build`) first
inspects the actual EMS container and only uses the last known-good pair when its
EMS digest, revision and build ID match that running container; it then starts an
Admin reconnect without accepting an image repository from the browser. Neither
recovery action marks the target known-good.

## CI

The stable ([`.github/workflows/docker-publish.yml`](../../.github/workflows/docker-publish.yml))
and feature ([`.github/workflows/docker-feature-publish.yml`](../../.github/workflows/docker-feature-publish.yml))
workflows pass the **same** revision/build_id/channel/release_tag build args to
both the Admin and EMS image builds, and a verification step fails the build if
the Admin OCI labels, the Admin embedded `system-build.json`/`resource-manifest.json`
and the EMS build identity disagree. There is one Admin image per paired system
build — an older Admin image is never reused for a new EMS release.
Both workflows derive the revision from `git rev-parse HEAD` after checkout, so
a scheduled `main` checkout cannot be stamped with the workflow trigger's
different SHA. The development build additionally requires the two to agree: it
is dispatched from the branch it builds, and it fails if the checkout is not
`github.sha`.

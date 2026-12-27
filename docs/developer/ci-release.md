# CI and release

How continuous integration and image publishing work for this repository. For
the local test commands these mirror, see [testing.md](testing.md).

## Naming

A workflow is named for the product it ships or gates, and every job it runs
carries that product as its first word. Three prefixes, and the set is closed:

| Prefix | Ships | Workflows |
|---|---|---|
| `Appliance ` | the Raspberry Pi product — Manager `.deb`, OS image, fleet index | `appliance-image.yml`, `appliance-manager-release.yml` |
| `EMS ` | the paired EMS controller and Admin console | `docker-publish.yml`, `release-catalogue.yml`, `stable-tag.yml`, `docker-feature-publish.yml`, `docker-feature-cleanup.yml`, `admin-replacement-canary.yml`, `generated-config-template.yml` |
| `Repo ` | ships no product, gates both; publishes the documentation website | `simulated-regression-tests.yml`, `playwright-e2e.yml`, `docs-site.yml`, `docs-site-publish.yml`, `dependency-refresh.yml` |

There is deliberately no `Admin ` prefix: the two container images ship as one
`build_id`/`channel` identity and `admin/releases.py` treats them as a single
system build, so splitting them in the pipeline names would describe something
the code does not do.

The prefix is not decoration. Branch protection and the required-check picker
show a job's name with no workflow around it, and two workflows here each had a
job called `publish` — one publishing an OS image, one publishing a signed
package. They now read `Appliance image publish` and `Appliance Manager
publish`.

Job **names** are display text and free to change. Job **ids** are not: they
carry the `needs:` graph, and `tests/test_appliance_release_identity_gate.py`,
`tests/test_appliance_image_release_contents.py` and
`tests/test_docker_publish_workflow.py` index them directly. A name that has
been entered as a required status check is frozen in a third way — renaming it
orphans the check, and pull requests then block for good on a status that will
never report again.

## Tagging

Each product is released by pushing a tag, and each has its own namespace. The
namespaces are not cosmetic: `admin/releases.py` offers every non-draft release
of this repository to the operator as an EMS system build and decides which ones
by `VERSION_PATTERN.fullmatch(tag)`. There is no product marker on a release, so
the tag's shape is the only thing telling the console that an OS image is not an
EMS build it can install.

| Tag | Product | Runs | Produces |
|---|---|---|---|
| `v<x.y.z>` | EMS + Admin | `docker-publish.yml` | the two GHCR images, `stable` when it is the newest release, then a run on `main` it starts itself for `latest` |
| `appliance-manager-v<x.y.z>` | Appliance Manager | `appliance-manager-release.yml` | a signed `.deb` and the index the fleet reads |
| `appliance-image-v<x.y.z>` | Appliance OS image | `appliance-image.yml` | one prerelease carrying an image per board |

`v<x.y.z>` is the only namespace allowed to parse as a version, and nothing else
may ever take that shape. `tests/test_appliance_image_tag_namespace.py` reads the
patterns back out of the workflows and instantiates them with values chosen to
break them, so a workflow added later cannot quietly claim the shape.

Two of these tags can never be reused. `appliance-manager-release.yml` refuses a
version whose release already exists, and the image workflow refuses a tag whose
release is already published — a published version is not rewritten, because an
appliance that already fetched it would be holding different bytes under the same
name. Cutting the wrong tag therefore costs the version, not just the run.

No product records its version in the source tree. A tag is passed into the build
and stamped into the artefact — an OCI label for the EMS images, the `Version:`
field for the Manager package — and read back from the artefact at runtime. A
build with no tag behind it is a development build and says so
(`0.0.0~dev.<revision>` for the appliance, the `latest` channel with an empty
version for EMS), in a form that sorts below every release and that `is_stable`
refuses to publish.

The image workflow still publishes weekly under `appliance-image-ci-<run>`. A tag
push is for a build worth naming — a hardware-validation round, a support thread,
a line in a document — and both forms publish as a *prerelease*: a hosted runner
is refused at signing time by design, so nothing this workflow builds is signed,
whatever started it.

`appliance-manager-index` is not in the table because it is not a release
namespace: it is one fixed tag holding the index, pinned by absolute URL inside
every flashed image, and it can never move. See
[../appliance/manager-releases.md](../appliance/manager-releases.md).

## Continuous integration

Workflow: `.github/workflows/simulated-regression-tests.yml`, named **Repo PR
gate**. It runs on every pull request and on pushes to `main`:

- `Repo static checks` — Ruff lint, compile check, generated config template,
  the licence inventory and `reuse lint`
- `Repo python <group> (<python-version>)` — the four functional groups (`core`,
  `admin`, `mqtt`, `power-control`) across the supported Python versions
  (currently 3.11 and 3.14), each through `scripts/test-pr.sh`
- `Repo power-control regression`
- `Repo System Build compatibility`
- `Repo docker smoke test`, `Repo docker-first setup e2e (1/4)` to `(4/4)`,
  `Repo InfluxDB analytics e2e`. The docker-first job runs as four shards of
  whole test files ([Testing](testing.md#pull-request-groups)). It proves the bundled
  InfluxDB pin on the real images (`tests/test_influx_upgrade_real_images.py`):
  the upgrade and the way back from the oldest image an installation may run,
  `influxdb:2.7.12`, and from the pin of the commit the run compares with (a
  pull request's base, a push's previous commit), which a step before the
  tests reads and hands over as `EMS_INFLUX_UPGRADE_FROM`. Where the current pin
  is no upgrade from it -- the same, or a revert of a bump -- only the oldest
  start runs, and a base commit that cannot be fetched is named as a warning.
- `Repo Docker browser e2e` — the tests marked both `docker` and `browser`,
  which need a real Mosquitto and Chromium and Firefox at once: the MQTT
  mapping from a played Shelly plug to the EMS reading it
  (`tests/test_mqtt_mapping_browser_end_to_end.py`). The Docker job above runs
  `docker and not browser`, so each Docker-marked test runs in exactly one of
  the two. With `EMS_REQUIRE_REAL_MQTT_TESTS=1` a missing browser or broker
  fails the job, and so does a run in which nothing passed.
- `Repo PR gate` — waits on all of the above and fails if any of them did

The groups are an exact partition of the non-Docker suite. Functional markers
overlap by design, so execution ownership is resolved by the fixed priority
`docker > power-control > mqtt > admin > core`; each group subtracts the groups
that outrank it. `tests/test_test_classification.py` fails when the union stops
covering the full collection *and* when any two groups would run the same test.
Each job prints its selection and fails when that selection unexpectedly
collects nothing.

`Repo PR gate` is the intended required status check for `main`. Branch
protection holds a list of names and cannot say "all of them", so requiring the
jobs individually means naming every matrix cell and leaving every future cell
unrequired. The gate waits on all of them instead, which keeps the required list
at one name per workflow while new jobs are picked up by adding them to its
`needs`. `tests/test_ci_gate_covers_every_job.py` fails when a job is added
without being listed.

The three jobs that build one of this repository's images — `Repo System Build
compatibility`, `Repo docker smoke test` and `Repo docker-first setup e2e` —
pull the Dockerfiles' base images in a step of their own first, through
`scripts/prepull_base_images.py`. Both base images come anonymously from Docker
Hub, and an anonymous pull fails for reasons that have nothing to do with the
branch: on 2026-09-12 the token endpoint reset the connection twice in a row and
the System Build gate died in `docker build` with "failed to resolve source
metadata", after which the gate refused the whole run. The pull step is allowed
to retry because pulling is all it does; the build after it is not, so a broken
Dockerfile still fails on its first try instead of three times slower. Since
`docker build` without `--pull` resolves a tag that is already in the local
image store, a green pull step leaves the build with no registry to fail
against. The images are read out of the `FROM` lines rather than listed in the
script, so a base image bump needs no second edit, and
`tests/test_ci_base_image_prepull.py` fails when a job that can build an image
does not pull first. `Repo Docker browser e2e` builds nothing but runs the
built-in broker's Mosquitto image, and pulls it the same way with `--image`.

The offline power-control regression tests behind it are deterministic and need
no hardware, network, or secrets.

See [testing.md](testing.md) for the marker dimensions and the matching local
commands, and [../quality-and-maintenance.md](../quality-and-maintenance.md)
for the user-facing summary of what is checked before release.

## What runs on a merge and not on a pull request

There is no nightly schedule. A pull request answers in about seven minutes,
and the runs across the whole suite go to the push to `main` instead, where
they take about ten. Both jobs carry `if: github.event_name == 'push'`, so a
pull request skips them and the gate counts a skip as a pass.

In `simulated-regression-tests.yml`:

- `Repo full suite (<version>, suite)` — the whole non-Docker collection on
  3.11 and 3.14, on four workers (`-n auto --dist loadfile`, a file on one
  worker, as in the groups)
- `Repo full suite (<version>, deprecations)` — the same collection as the
  strict deprecation-warning run (`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, `-p
  xdist`, `-W error::DeprecationWarning`), a job of its own beside it. The
  filter reaches the workers through `PYTHONWARNINGS=error::DeprecationWarning`:
  `-W` alone sets it in the controller only, and a deprecation inside a test
  would pass. The variable also reaches every Python process a test starts, so
  a deprecation makes such a child process fail, which a test that checks its
  exit status or output sees

In `playwright-e2e.yml`:

- `Repo browser <browser> full` — the complete Chromium and Firefox Admin
  suites, the same projects the pull request runs `--grep`-narrowed

The full suite is not extra coverage. The five pull-request groups are an exact
partition of the same collection, each on four workers with a file kept on one
worker, so every test in it already ran. What the full suite adds is test files
of two groups meeting on one worker. Until 2026-11-27 it ran in one process,
where every file met every other, and took about 25 minutes per run, two runs
one after the other; on four workers it keeps part of that at a quarter of the
time. Two files that land on two workers are not checked against each other;
in the 60 merges before the change the full suite never failed where the
groups had passed.

The Docker-first and System Build tiers used to be duplicated on the nightly
schedule. They are not duplicated anywhere now: `Repo docker-first setup e2e`
and `Repo System Build compatibility` run the identical selections on every
pull request.

`Repo pinned rpi-image-gen tree` runs on both, because it takes about twelve
seconds and the upstream-tree tests skip themselves unless a job fetches a real
tree — without it nothing exercises the contract the image is built against.

The Admin replacement journey is deliberately not duplicated. It upgrades the
Admin of the previous stable release to the Admin/EMS pair of the latest stable
release — the upgrade an installation takes, for example v0.8.13 to v0.8.14 —
and may only run against immutable published digests.
`.github/workflows/admin-replacement-canary.yml` resolves the pair with
`scripts/resolve_canary_builds.py`: which releases are stable, and in which
order, is the Admin's own release listing over the release catalogue built from
the GitHub Releases, so prereleases are never a side; each tag is then resolved
to the digest of its registry manifest, and its build identity is read from the
image labels and held to the Admin's own System Build pairing rule. The runner
pulls the three images by digest and probes both Admins for the hooks of
`tests/e2e/admin-test-contract.json` before the first container starts. That
workflow owns the gate end to end and runs on its own weekly schedule plus
`workflow_dispatch`, which can name a different stable source or target. No
stable pair, a listing that warns of releases it could not read, labels that
are not one System Build, identical Admin digests or an Admin without the
contract's hooks fail it as a blocked precondition instead of skipping. Both sides are released Admins while the page objects come from the
checkout, so a hook the page objects start to rely on keeps the canary red until
two stable releases serve it.

## Generated config template

Workflow: `.github/workflows/generated-config-template.yml`. `config/config.json`
is generated from `ems/config_catalog.py` via `tools/build_config_template.py`.
When a pull request changes the catalog, the builder, or the template, this
workflow regenerates and updates `config/config.template.json` so the tracked
template never drifts from the catalog.

## Docker image publishing

Workflow: `.github/workflows/docker-publish.yml`, named **EMS release** (job **EMS release publish
image**). It builds `linux/amd64` and `linux/arm64` images and publishes to
GHCR. It runs on:

- `v*` tags, which publish the release and then start the workflow once on
  `main`, so `latest` follows a release within about an hour; that run is its
  own run under Actions, red if it fails,
- a weekly schedule, Mondays at 03:00 UTC, which rebuilds `latest` from `main`
  (so upstream base-image fixes are picked up), and
- manual `workflow_dispatch` on `main` (Actions → **EMS release** → **Run
  workflow**), which publishes a new `latest` between the weekly builds.

A push to `main` does not build `latest` (owner 2026-11-14): with several
branches merged one after another, every merge built and published a new
`latest` for the installations that follow it. What only this workflow checks
— the arm64 build, the Admin/EMS system-build pair metadata and the image
sources — therefore runs on the weekly build, a manual run or a release tag,
not on every merge; run it by hand before cutting a release to find a problem
before the tag does. A failed weekly run is not retried on its own; start it
again by hand.

Before it builds, the job runs the full non-Docker test suite only where CI has
not already passed it on the same commit: it asks the Actions API for a green
push run of `simulated-regression-tests.yml` on `main` for the checked-out commit
whose `Repo full suite (<version>, suite)` jobs all passed, and names that run in
the job summary. Otherwise (no such run yet, a failed or skipped suite, an API
error, which the job names as a warning) it runs the same command as CI's full
suite, `pytest -q -n auto --dist loadfile -m "not docker" tests/`, spread over
the runner's cores. The weekly build always runs it (owner 2026-12-03): the
dependencies in `requirements.txt` are not pinned, and that build exists to take
the versions of the day, which no CI run has seen. A release tag or a manual run
of a merged commit therefore spends its time on the images, not on a second run
of the suite (about 25 minutes before, one core).
`tests/test_release_suite_reuse.py` pins the query, the fallback and the pairing
with the CI job names.

Tag builds are only published if the tag commit is contained in `main`. Images
carry OCI and build-identity labels (`release_tag`, `build_serial`, `build_id`,
`channel`) derived from the build-identity step; EMS derives its runtime version
from this build identity. The Admin Console image is published as
`ghcr.io/basecubedev/ems-solarflow-admin`.

For stable installations, pin a release tag in `docker-compose.yml` rather than
`latest`.

Both images are pushed by digest, without a tag. The job then collects the
source of their third-party components from the images as pushed
(`scripts/image_sources.py collect`: Debian source packages, the CPython
release, Python sdists, copyleft Go modules; every program dpkg does not own with its
recorded checksum has to be CPython's or a Go program the image's notices
match), pushes it by digest as
`ghcr.io/basecubedev/ems-solarflow-sources` and checks that the registry serves
it without credentials. Only then does the last step tag the source and then
both images (`docker buildx imagetools create`, which keeps each digest) and
check every tag anonymously against its digest. It tags in two passes: first
each image's own tag (the source's build id; in a development build the
immutable tag of all three), then the shared ones (`vX.Y.Z`, `latest`, the
branch tags), the source first each time. A run that fails before that step
moves no public tag; it leaves untagged images, which a development build
deletes again by their digests (only versions that carry no tag but the run's
own) and a release run leaves for its next run to supersede. A failure while
the shared tags move can leave them on different builds of the three images;
each build's source stays under its own tag, and a re-run moves them together.
Runs of one ref queue rather than overlap, so tags move in run order. A new GHCR
package starts private: the first run creates `ems-solarflow-sources` and then
fails the check, so set the package's visibility to public once in its settings
and re-run; until then no run moves a tag. The development build does the same under its feature tags, its
pruning keeps or deletes the images and the source of one build together, and
the branch cleanup deletes them with the images; a package's last tagged
version, which GHCR refuses to delete, is kept.

### The stable tag

`stable` names the newest release on all three images, the way `latest` names
`main`. The Admin installer (`deploy/admin/install-admin-console.sh`) and the
runtime compose files in `deploy/admin/` install it unless `--tag` or
`EMS_ADMIN_TAG` names another tag. Workflow `stable-tag.yml`, named **EMS stable
tag** (job **EMS stable tag move**), moves it with `scripts/stable_tag.py`:

- after every `v*` tag, once the release run has tagged the images
  (`docker-publish.yml`, job `move-stable`);
- by hand (Actions → **EMS stable tag** → **Run workflow**), once after this
  workflow first reached `main`, because no release run had named `stable`
  before, and after a failed move.

Each run names the newest release whose three images are all published under
its tag: a tag `vX.Y.Z` with no suffix, the newest such tag on `origin` when the
run starts. A release whose images are not all tagged yet is passed over, and
its own run names it once they are. So a release candidate or a patch of an
older line leaves `stable` on the newest release, and a run that GitHub
cancels while it waits in the group (a concurrency group keeps one run
waiting and cancels the one it replaces) loses nothing, because the run that
replaced it names the same release; its release run shows that job as
cancelled all the same. A tag counts as not published only when GHCR answers
404 each time it is asked over about twenty seconds, since a tag pushed a
moment ago can still be answered 404 once. Any other failure to read the
registry fails the run, so `stable` never moves back to an older release
because GHCR could not be read. The source image is tagged
first and the Admin image last, each keeping its digest and checked against it
without credentials, like the release run's own tags. While a move runs, or
after one that failed partway, `stable` can name the new source beside the old
binaries; each binary's source stays under its own release tag, and the next
run puts all three on one release.

`stable` is a channel, not a version. The Admin reads the release from an
image's labels, and a compose file that says `:stable` names no installed
release (`admin.installed_release.CHANNEL_TAGS`). When the assistant installs
the EMS, it brings the Admin Console to the release it installs, so the
compose file names that release's image from then on.
`tests/test_stable_tag.py` and `tests/test_docker_publish_workflow.py` pin the
rule and the wiring.

## Release catalogue

Workflow `release-catalogue.yml`, jobs `publish-release-catalogue` and
`verify-release-catalogue`. The first runs
`scripts/release_catalogue.py build`, which asks the GitHub API once --
authenticated, in CI -- for the release list and, per release, whether the
setup resources are present in its tree, and writes the answer as
`release-catalogue.json` to the `development-build-catalogue` branch. The
Admin reads that one file over `raw.githubusercontent.com`, which is a content
CDN and not counted against the API limit.

The list is the repository's GitHub Releases, not its tags: a tag carries no
channel and no notes, the Release object does. So the file has to follow the
Release object, and it is rebuilt from two directions. `docker-publish.yml`
calls the workflow after the images of a tag are pushed, and the workflow runs
on its own whenever a Release is published, edited or deleted -- whichever
happens last leaves the file correct, so it no longer matters whether the tag
or its Release comes first. Before the release trigger existed, v0.8.6 was
tagged, its images were published and the catalogue was rebuilt twenty minutes
before its Release was created, and nothing rebuilt it afterwards.

This replaces what every installation used to do on every visit to
Maintenance -> Upgrade: the release list plus one `git/trees` read of roughly
half a megabyte per eligible tag, a dozen unauthenticated calls against a limit
of sixty an hour per address. A few visits after an upgrade emptied that
budget, and an empty budget emptied the list down to whatever was cached.

The catalogue is rebuilt in full on every run, so it needs no seed and a single
stale entry cannot survive. It is always written from the default branch,
whatever ref started the run, so a Release edited on an old tag never checks
out a tree without the script. The build-and-publish job holds one concurrency
group, in which the newest queued rebuild is the one that runs last; the
verification is a job of its own outside that group, because it may wait
minutes -- for the CDN, or for a Release that is not there yet -- and inside
the group it would hold back the very rebuild that Release triggers. The
resource rule is `admin.releases.resources_present`, imported by the script,
so the Admin's own check and the catalogue can never disagree about what
"present" means.

The file also names the rolling build, `latest`: the content digest of the EMS
image's `latest` tag as the registry serves it while the catalogue is written,
and from that image's labels the commit, the build serial, the build time and
the release it was built past. It is read anonymously from GHCR with the
canary's registry reader (`scripts/resolve_canary_builds.py`), so every rebuild
names the `latest` that is published now, whichever run started it; the
workflow's own runs rebuild the catalogue after each `latest` build, weekly and
manual runs included (`tests/test_docker_publish_workflow.py` holds that). A
registry that cannot be read, whatever the error, or an image whose labels name
no such build, leaves the entry out, says so on stderr, and the catalogue is
written all the same: the Admin then shows `latest` without its build, as
before. The Admin's loader holds the entry to the same rule
(`admin.release_catalogue.validated_latest_build`) and leaves out one it cannot
read rather than the whole catalogue.

The run is reported as done only once `scripts/release_catalogue.py verify`
reads the release it was started for back through the Admin's own loader from
the public URL: the tag of a tag run, the Release of a release event, and
otherwise -- on a branch run, for a deleted Release, for a draft, which the
catalogue leaves out on purpose, or for a Release whose tag it never lists,
such as an Appliance Manager or image release
(`scripts/release_catalogue.py lists` applies the rule `build` uses) -- the
newest entry the run wrote. A tag run
whose Release does not exist yet waits up to ten minutes for it -- publishing
the Release inside that window rebuilds the file through the release trigger
and the tag run turns green -- and after that it is red with a hint, instead of
green with a file that does not list the release. An Admin that cannot read the
catalogue falls back to the API path unchanged; a catalogue it cannot trust is
treated as unreadable, never as empty.

## Development build publishing (testing only)

Workflow: `.github/workflows/docker-feature-publish.yml` ("EMS development
build"). Manual-only (`workflow_dispatch`) build of the EMS and Admin images
from a development ref, without touching the stable release path. It never
publishes `latest`, `v*`, `stable`, or `rc`, marks its images with
`de.basecubedev.ems.channel=development`, and writes a public **development
build catalogue** entry only after the pushed images pass remote verification.

**The workflow is dispatched from the branch it builds.** There is no `ref`
input: the branch selector in the run dialog is the only way to choose a source,
and every job checks out with no ref of its own, so they all land on the commit
GitHub pinned the run to. `resolve-source` and the publish job each assert that
the checkout equals `github.sha`, so a branch moving mid-run cannot change what
is published.

That is a security boundary, not a convenience. An Actions cache is scoped to
the ref of the *run*, not to what the run checked out. A `ref` input made those
two independent choices — start the run from `main`, build a branch — and the
gates then executed unmerged code while holding a cache token for the default
branch's scope, which `docker-publish.yml` restores from under lockfile-derived
keys. The procedure below used to say to pair them by hand (select the branch,
then name it again as the input), so the safe pairing was documented but never
enforced. Taking the branch from the run makes them the same thing: the run sits
in that branch's scope, which can read the default branch's cache and write only
its own. `tests/test_ci_development_build_cache_scope.py` owns the property.

Two consequences worth knowing before you dispatch:

- **The branch you build must carry this workflow file**, because a
  `workflow_dispatch` run executes the definition from the ref it was started
  on. A branch forked before the file existed cannot be development-built until
  it is rebased. The default branch still decides whether the workflow is
  listed at all.
- **Only a branch or tag tip can be built.** The dispatch ref selector takes no
  commit SHA, so rebuilding an exact historical commit means pointing a branch
  at it first. The old `ref` input accepted anything git resolved.

A `Reject protected release refs` guard in `resolve-source` fails the run before
any gate or package write when the dispatched ref — or the commit a tag at HEAD
points at — is a protected release ref (`main`, `master`, `latest`, `stable`,
`rc`, or a `v*` tag). Intended development refs (`feature/…`, `fix/…`,
`develop/…`) are allowed. Job permissions are least-privilege: gates are
`contents: read`, only `publish-feature-ghcr` holds `packages: write`, and only
the catalogue jobs hold `contents: write`.

### Pre-publish gates

`publish-feature-ghcr` depends on all four gates below, so no image is pushed
before every one of them is green. Each checks out the run's own revision.

| Job | What it runs |
| --- | --- |
| `mqtt-release-contract` | `ruff check .`, `compileall`, `tools/build_config_template.py --check`, then `pytest -m mqtt_release` and `pytest -m "simulation and power_control"` |
| `packaged-system-build-smoke` | packaged Admin three-build Chromium smoke |
| `mosquitto-lifecycle` | the real-broker contract against a live Mosquitto |
| `package-smoke` | Admin/EMS image builds plus the paired startup contract |

`mqtt-release-contract` fails when either pytest selection executes no tests, so
a renamed marker cannot turn an empty run into a green release gate.

`mosquitto-lifecycle` runs the complete documented real-broker set —
`test_zendure_mqtt_broker_mosquitto.py`, `test_mqtt_real_mosquitto.py`,
`test_mqtt_real_mosquitto_acl.py`, `test_mqtt_real_mosquitto_tls.py`,
`test_mqtt_real_legacy_flow.py`. `tests/test_mqtt_release_fail_closed.py` owns
that list and `tests/test_docker_feature_publish_workflow.py` pins the workflow
to it, so the two cannot drift. With `EMS_REQUIRE_REAL_MQTT_TESTS=1` a missing
Docker CLI, an unreachable daemon, a broker that fails to start, or an
all-skipped run fails the gate instead of passing quietly.

Both images publish under the sanitized `dev-<safe-ref>` prefix plus the
canonical immutable tag (`dev-<branch-slug>-<ref-hash>-<short-sha>-<run-id>-<attempt>`),
for both `ghcr.io/basecubedev/ems-solarflow-api-control` and
`ghcr.io/basecubedev/ems-solarflow-admin`. See
[../technical/system-build-pairing.md](../technical/system-build-pairing.md)
for the paired build identity and tag policy.

> **Warning:** Development builds are for testing only. They do not carry a
> stable release version and must not be used for stable installations.

### Safe publish order

The workflow must already exist on the repository **default branch** before it
can be dispatched reliably — a `workflow_dispatch` workflow is only selectable
once its file is present on the default branch — and on the **feature branch**,
whose copy is the one that actually runs. The bootstrap is a separate,
workflow-only commit off `main` (branch `ci/development-build-workflow-bootstrap`);
it must never carry the feature implementation. Then:

1. Merge the workflow-only bootstrap into the default branch.
2. Push the feature branch.
3. Open **EMS development build** in GitHub Actions.
4. Select the feature branch in the run dialog. That is the whole input — the
   workflow builds the branch it is started from.
5. Confirm the commit printed by `resolve-source`.
6. Allow all release gates to complete (see **Pre-publish gates** above).
7. The catalogue entry is written only after the pushed images are pulled back
   and the remote packaged Admin browser canary passes.

Never bypass a failed gate by editing the catalogue by hand. If any
post-push verification fails, no installable catalogue entry is created or kept;
use `.github/workflows/docker-feature-cleanup.yml` to remove the produced tags.

Cleanup: `docker-feature-cleanup.yml` runs on branch deletion. It sanitizes the
deleted branch name with the same logic and deletes only GHCR versions tagged
`dev-<safe-ref>` or `dev-<safe-ref>-*` and their catalogue entries, leaving
release tags untouched. The GitHub Packages API answers a long listing with an
occasional 5xx (two cleanups failed on an HTTP 502 on 2026-12-03): every
Packages call is asked again after a 5xx, up to five times with a growing pause,
and nothing else is asked again (a 404 still counts as already absent). Reading
the catalogue alike: a 404 means there is no catalogue, a 5xx is asked again,
anything else fails. A failed cleanup is started again with **Re-run jobs** on
its run.

## Build caching

Both publish workflows use the native BuildKit GitHub Actions cache
(`type=gha`); only `docker-publish.yml` adds the built-in pip cache on a host
setup step. Caching is a performance optimization only: a cache hit never stands
in for a build, validation, or publication gate, and never becomes part of image
identity.

Four owned, stable cache scopes keep layers from leaking between images or
pipelines:

| Scope | Used by |
| --- | --- |
| `ems-release-v1` | EMS release builds (`docker-publish.yml`) |
| `admin-release-v1` | Admin release builds (`docker-publish.yml`) |
| `ems-feature-v1` | EMS feature builds (`docker-feature-publish.yml`) |
| `admin-feature-v1` | Admin feature builds (`docker-feature-publish.yml`) |

EMS and Admin never share a scope, and feature builds never write into a
release scope. Scopes carry nothing volatile (no SHA, run ID, attempt or tag),
so they stay stable across commits and reruns and actually reuse. Bump the
`-v1` suffix (defined once as workflow-level `env`) for a deliberate reset.

Per pipeline: the local single-platform validation build **imports** its scope;
the final multi-platform push is the authoritative **exporter** (`mode=max`).
In the feature pipeline, `package-smoke` runs first and exports both feature
scopes to warm them for `publish-feature-ghcr`, and the packaged Admin browser
gate is prebuilt from `admin-feature-v1`. A cache miss, empty cache, or
unavailable entry simply rebuilds; no build carries `continue-on-error`, and
digest-based remote verification of published images is unchanged.

## Release / review archives

`.gitignore` controls what Git **tracks**; `.dockerignore` controls what enters
the **Docker build context**. They are separate lists — a path excluded from
Git is not automatically excluded from the Docker context, so both must cover
local secrets and runtime data. The repository may be built from a real working
installation, not only a clean checkout, so `.dockerignore` excludes
`config/`, `data/`, `.env`, `backup/`, `deploy/docker/influxdb.env`, local
virtualenvs, Node modules and caches while still re-including the required
`config/config.template.json` and build scripts.

Build source archives with `git archive` so only tracked files are included.
This keeps local runtime data and secrets (`.venv/`, `__pycache__/`,
`data/*.sqlite`, `data/influxdb/`, `deploy/docker/influxdb.env`, …) out of the
archive, since those are all gitignored:

```bash
git archive --format=tar.gz -o ../ems-solarflow-api-control-clean.tar.gz HEAD
```

Do not hand-roll archives with `tar`/`zip` from the working tree — those pull in
ignored runtime/build artifacts and may leak local credentials. A
working-directory archive may contain local Admin/EMS credentials (Zendure
tokens, MQTT secrets, InfluxDB tokens) and must never be uploaded as a release
artifact.

## Documentation website

Workflows: `.github/workflows/docs-site.yml`, named **Repo docs site**, builds
and checks the site on every pull request, and `docs-site-publish.yml`, named
**Repo docs site publish**, builds it on `main` and publishes it to GitHub
Pages. See [docs-site.md](docs-site.md).

## Dependencies and security scanning

Dependabot tracks Python, npm, Docker and GitHub Actions updates
(`.github/dependabot.yml`). npm comes once a month in two groups:
`frontend-build` (Vite, Svelte, the Svelte plugin, Lucide, Inter), whose update
changes the committed Modern builds, and `test-tools` (Playwright), which does
not. Python comes once a week. A package that both `requirements.txt` and
`deploy/admin/requirements.txt` name is in the `shared` group, grouped by
dependency name, so it gets one pull request for both manifests; one that
raised the EMS floor alone would fail `tests/test_python_requirement_floors.py`,
which also keeps the group's list equal to the packages the two manifests
share. Dependabot still splits a package whose constraints in the two manifests
admit no common version, and it cannot rebase or recreate a pull request of
this group
([dependabot-core#14780](https://github.com/dependabot/dependabot-core/issues/14780)),
which is why the group holds no other package: a conflict in one is resolved
by hand, the inventory row with `python tools/check_third_party_licenses.py
--fix-versions`. Its title names only `/`
([dependabot-core#15892](https://github.com/dependabot/dependabot-core/issues/15892))
although it changes both manifests. Security updates are not grouped and come
per manifest. CodeQL security
scanning is enabled through GitHub default setup for this repository; it is not
a checked-in workflow file. Updates still require passing tests and review.

### Dependency refresh

A Dependabot pull request changes manifests and nothing else, while five
committed things follow from them: the Modern builds under
`dashboard/static/modern/`, `admin/static/modern/` and
`appliance/static/modern/`, which **Repo browser dashboard (chromium)**
rebuilds and compares; the brand assets in `docs/assets/brand/`, whose chat
icons carry Lucide icons and which `frontend/shared/tests/brand-assets.test.js`
compares; the inventory's Version cells and its optional platform packages,
which `tools/check_third_party_licenses.py` compares; the copyright years
`REUSE.toml` names for the bundles, which `tools/reuse_bundle_holders.py` and
`tests/test_reuse_compliance.py` compare with the `licenses.json` each build
writes; and the copies of the bundled InfluxDB pin, which
`tools/bundled_influxdb.py` compares. Workflow
`.github/workflows/dependency-refresh.yml`, named **Repo dependency refresh**,
makes all five on every Dependabot push and pushes them as one commit onto
the Dependabot branch; the pull request's checks then run on that commit.

- `Repo dependency refresh build` checks out the Dependabot commit, runs
  `npm ci` and `npm run build:modern`, draws the brand assets again with
  `node tools/build_brand_assets.mjs` when `--check` finds an SVG that no
  longer matches the Lucide icons (only then is Chromium installed, which
  renders the PNG files), and hands the output on as a patch. A drawing that
  fails leaves the brand as it was, with a warning, and the rest of the
  refresh still goes out. It runs the updated packages' code and therefore holds no secret and
  no write permission.
- `Repo dependency refresh push` holds the deploy key and runs no action at
  all, so a Dependabot update of an action never reaches the key; it fetches
  the patch through the REST API and the commit with plain `git`. It stages
  from the patch only regular files with plain names inside the three build
  directories and SVG, PNG and ICO files inside the brand directory, writes
  them to the working tree once every check has passed, rewrites the
  inventory itself with
  `python3 -I tools/check_third_party_licenses.py --fix-optional-platform --fix-versions`
  from the Dependabot commit, moves a copyright year a bundled package moved
  (Svelte each January) in `REUSE.toml` with
  `python3 -I tools/reuse_bundle_holders.py --fix`, carries a moved InfluxDB pin into the installers, the
  root and developer compose files and the inventory with
  `python3 -I tools/bundled_influxdb.py --sync`, and pushes. A push made with `GITHUB_TOKEN` would start
  no workflow, so the checks would never report on it. The push is a
  fast-forward onto the commit the build saw, so a newer Dependabot push is
  never overwritten; its own run takes over.
- `Repo dependency refresh gate` waits on both, like every pull-request
  workflow's gate. The push waits on the build, the one chain a gated workflow
  has, so the gate also fails a push that was skipped after a build that ran.

What the rewrite cannot settle stays red for a person: a changed license of a
locked npm package, an optional package whose lockfile entry holds more than
a plain name, version, licence or platform, a new package in a bundle, whose
holder `REUSE.toml` does not name under any year, a brand drawing that fails,
and a Docker base image (a new Python or InfluxDB changes
what the images ship). The hand-kept tables (Python transitive, distributed
binaries) are not checked against the update and need a person's look when it
matters.

The checks that run on the refresh commit run as a push by the deploy key, not
as Dependabot: they get the repository's Actions secrets and a `GITHUB_TOKEN`
with every permission their workflow declares, as they would after pushing the
same commit by hand. The updated actions run in them before anyone has reviewed
the pull request; `EMS config template update`, which writes to the branch,
runs on an update of its own workflow file. No workflow a pull request starts
reads a secret today.

Dependabot does not rebase a pull request that carries someone else's commit.
When one goes stale or conflicts, comment `@dependabot recreate`; the refresh
runs again on the new commit. A pull request of the Python `shared` group
refuses that command (see above) and is resolved by hand.

One-time setup, by the repository owner:

1. Make a key pair without a passphrase on a trusted machine:
   `ssh-keygen -t ed25519 -N "" -C dependency-refresh -f dependency-refresh`.
2. *Settings → Deploy keys → Add deploy key*: paste `dependency-refresh.pub`
   and tick *Allow write access*.
3. *Settings → Secrets and variables → Dependabot → New repository secret*:
   name `DEPENDENCY_REFRESH_KEY`, value the content of `dependency-refresh`.
   It has to be a Dependabot secret: a workflow that Dependabot starts gets no
   Actions secrets.
4. Delete both files from the machine.

The key is as strong as a collaborator: it can push any branch, any tag and any
workflow, and a workflow it pushes runs with write access to the GHCR images.
It is therefore kept as a Dependabot secret only, which no workflow except this
one reads, and only the push job sees it. If it may have leaked, delete it
under *Settings → Deploy keys* together with the Dependabot secret; the push
job then fails until a new pair is set up. A tag ruleset that restricts creating `v*`,
`appliance-manager-v*` and `appliance-image-v*` to the owner additionally keeps
it from starting a release; it leaves the tags the workflows keep themselves
(`appliance-image-latest`, `appliance-manager-index`, `appliance-image-ci-*`)
alone.

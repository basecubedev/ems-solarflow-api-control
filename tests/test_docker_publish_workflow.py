# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Static contract: published Docker images carry a monotonic build identity.

`latest` is a channel, not a version. Guided Upgrade must be able to compare
image identity (channel + monotonic serial), not tag name alone, so every
published image needs build-identity labels. These text assertions guard the
required labels and the channel-resolution rules against silent regressions.
"""

from pathlib import Path

import yaml

import pytest

pytestmark = [
    pytest.mark.contract,
]

ROOT = Path(__file__).resolve().parents[1]
PUBLISH_WORKFLOW = ROOT / ".github" / "workflows" / "docker-publish.yml"
DOCKERFILE = ROOT / "Dockerfile"


def _publish_steps():
    workflow = yaml.safe_load(PUBLISH_WORKFLOW.read_text(encoding="utf-8"))
    return workflow["jobs"]["publish-ghcr"]["steps"]


def _step(step_name):
    for step in _publish_steps():
        if step.get("name") == step_name:
            return step
    raise AssertionError(f"publish-ghcr has no step named {step_name!r}")


def _build_args(step):
    raw = (step.get("with") or {}).get("build-args", "")
    args = {}
    for line in raw.splitlines():
        line = line.strip()
        if not line or "=" not in line:
            continue
        key, _, value = line.partition("=")
        args[key.strip()] = value.strip()
    return args

# Runtime-visible build identity that CI passes into the image build so
# ems.build_info can read it without depending on OCI labels.
BUILD_IDENTITY_ARGS = (
    "EMS_RELEASE_TAG",
    "EMS_GIT_COMMIT",
    "EMS_GIT_COMMIT_SHORT",
    "EMS_GIT_DESCRIBE",
    "EMS_GIT_BRANCH",
    "EMS_GIT_DIRTY",
    "EMS_BUILD_ID",
    "EMS_BUILD_SERIAL",
    "EMS_CHANNEL",
)


def _text():
    return PUBLISH_WORKFLOW.read_text(encoding="utf-8")


def _dockerfile_text():
    return DOCKERFILE.read_text(encoding="utf-8")


def test_build_identity_step_resolves_channel_serial_and_id():
    text = _text()
    assert "id: build_identity" in text
    # Monotonic, human-readable serial + unique build id.
    assert "build_serial=${GITHUB_RUN_NUMBER}" in text
    assert (
        'echo "build_id=${release_tag}-${git_commit_short}-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"'
        in text
    )


def test_channel_rules_are_deterministic():
    text = _text()
    # Tag builds split into stable vs. rc; everything else is the latest channel.
    assert 'if [[ "${GITHUB_REF}" == refs/tags/* ]]; then' in text
    assert 'if [[ "${release_tag}" == *-* ]]; then' in text
    assert 'channel="rc"' in text
    assert 'channel="stable"' in text
    assert 'channel="latest"' in text


def test_required_build_identity_labels_are_published():
    text = _text()
    required_labels = (
        "org.opencontainers.image.version=${{ steps.build_identity.outputs.release_tag }}",
        "org.opencontainers.image.revision=${{ steps.build_identity.outputs.git_commit }}",
        "de.basecubedev.ems.channel=${{ steps.build_identity.outputs.channel }}",
        "de.basecubedev.ems.build_serial=${{ steps.build_identity.outputs.build_serial }}",
        "de.basecubedev.ems.build_id=${{ steps.build_identity.outputs.build_id }}",
        "de.basecubedev.ems.release_tag=${{ steps.build_identity.outputs.release_tag }}",
    )
    for label in required_labels:
        assert label in text, f"missing required label: {label}"


def test_release_identity_uses_the_checked_out_commit_everywhere():
    text = _text()
    assert 'git_commit="$(git rev-parse --verify HEAD)"' in text
    assert 'echo "git_commit=${git_commit}"' in text
    assert "${{ github.sha }}" not in text


def test_created_timestamp_comes_from_metadata_action():
    # org.opencontainers.image.created is emitted automatically by
    # docker/metadata-action; the build-push step must consume its labels.
    text = _text()
    assert "uses: docker/metadata-action@" in text
    assert "labels: ${{ steps.meta.outputs.labels }}" in text


def test_existing_image_tags_are_unchanged():
    text = _text()
    assert "type=ref,event=tag" in text
    assert (
        "type=raw,value=latest,enable=${{ github.ref == 'refs/heads/main' }}" in text
    )


def test_only_the_main_branch_rule_may_move_the_rolling_latest_tag():
    """``latest`` must stay a main-branch channel, never a release tag.

    docker/metadata-action defaults to ``latest=auto``, which appends ``latest``
    to every Git tag push regardless of the explicit main-branch rule. A release
    candidate would then own the rolling channel while its
    ``org.opencontainers.image.version`` label still names the release tag, and
    Admin rejects that pair with "image version label does not match the
    requested build tag". Both metadata steps must disable the default.
    """

    for step_name in ("Generate Docker metadata", "Generate Admin Docker metadata"):
        flavor = (_step(step_name).get("with") or {}).get("flavor", "")
        assert "latest=false" in flavor, (
            f"{step_name} must disable the metadata-action latest=auto default"
        )


def test_dockerfile_declares_runtime_build_identity_args_and_env():
    text = _dockerfile_text()
    for name in BUILD_IDENTITY_ARGS:
        assert f"ARG {name}=" in text, f"missing ARG {name}"
        assert f"ENV {name}=${name}" in text, f"missing ENV {name}"


def test_release_tag_env_is_empty_for_non_tag_builds():
    text = _text()
    # `latest`/main/schedule builds must not pass a channel name as the runtime
    # release version; the ems_release_tag output stays empty for them.
    assert 'ems_release_tag=""' in text
    assert 'echo "ems_release_tag=${ems_release_tag}"' in text
    # Tag builds still carry the real tag.
    assert 'ems_release_tag="${release_tag}"' in text


def test_workflow_forwards_build_identity_to_local_and_pushed_images():
    # Both the local content-validation build and the pushed multi-platform
    # build are Buildx action steps; caching them must not let their runtime
    # identity drift apart. Compare the semantic build-arg inputs, not the raw
    # shell that either step happens to use.
    local = _build_args(_step("Build local Docker image for content validation"))
    pushed = _build_args(_step("Build and push Docker image"))
    for name in BUILD_IDENTITY_ARGS:
        assert name in local, f"local build missing {name}"
        assert name in pushed, f"pushed build missing {name}"
        assert local[name] == pushed[name], (
            f"{name} differs: local={local[name]!r} pushed={pushed[name]!r}"
        )
    assert local["EMS_RELEASE_TAG"] == "${{ steps.build_identity.outputs.ems_release_tag }}"


def test_release_pair_verification_checks_complete_oci_and_bundle_identity():
    text = _text()
    start = text.index("      - name: Verify Admin/EMS system-build pair metadata")
    end = text.index("      - name: Build and push Admin Docker image", start)
    verification = text[start:end]

    for label in (
        "org.opencontainers.image.version",
        "org.opencontainers.image.revision",
        "de.basecubedev.ems.channel",
        "de.basecubedev.ems.build_id",
        "de.basecubedev.ems.release_tag",
    ):
        assert verification.count(label) >= 2, label
    assert "/app/release-resources/system-build.json" in verification
    assert "/app/release-resources/resource-manifest.json" in verification
    for field in (
        "system_tag",
        "channel",
        "revision",
        "build_id",
        "release_tag",
        "admin_image",
        "ems_image",
    ):
        assert verification.count(f"['{field}']") >= 2, field


def test_every_published_image_declares_the_release_it_contains():
    """The Admin orders a development build against this label on both sides.

    A `latest` image has no version of its own, so without it a rolling
    installation cannot say what it is running and cannot be compared to
    anything that is not numbered by this same workflow.
    """

    text = _text()

    assert "git describe --tags --abbrev=0 --match 'v*'" in text
    assert text.count(
        "de.basecubedev.ems.contains_release="
        "${{ steps.build_identity.outputs.contains_release }}"
    ) == text.count(
        "de.basecubedev.ems.release_tag="
        "${{ steps.build_identity.outputs.release_tag }}"
    )


def test_the_release_catalogue_is_published_after_the_images_and_verified():
    """One authenticated pass in CI stands in for a dozen calls per install.

    The catalogue job itself lives in ``release-catalogue.yml`` and is pinned
    by ``tests/test_release_catalogue_workflow.py``; what this workflow owes it
    is the order -- after the images -- and the tag the run published, so the
    job is reported done only once the file installations read lists it.
    """

    workflow = yaml.safe_load(PUBLISH_WORKFLOW.read_text(encoding="utf-8"))
    job = workflow["jobs"]["publish-release-catalogue"]

    assert job["needs"] == ["publish-ghcr"]
    assert job["permissions"] == {"contents": "write"}
    assert job["uses"] == "./.github/workflows/release-catalogue.yml"
    expect_tag = job["with"]["expect_tag"]
    assert "github.ref_type == 'tag'" in expect_tag
    assert "github.ref_name" in expect_tag
    assert "steps" not in job


def test_every_run_that_pushes_latest_rebuilds_the_release_catalogue():
    """The Admin compares `latest` with the build the catalogue names.

    A weekly or manual run pushes a new `latest`; a catalogue rebuilt only on
    tags would go on naming the old one for up to a week, and the Admin would
    call that old build the newest.
    """

    workflow = yaml.safe_load(PUBLISH_WORKFLOW.read_text(encoding="utf-8"))
    triggers = workflow.get("on") or workflow.get(True)

    publish = workflow["jobs"]["publish-ghcr"]["if"]
    catalogue = workflow["jobs"]["publish-release-catalogue"]

    assert {"schedule", "workflow_dispatch"} <= set(triggers)
    assert "github.event_name == 'schedule'" in publish
    assert "github.event_name == 'workflow_dispatch'" in publish
    assert catalogue["needs"] == ["publish-ghcr"]
    assert "if" not in catalogue


def _publish_workflow():
    return yaml.safe_load(PUBLISH_WORKFLOW.read_text(encoding="utf-8"))


def test_latest_is_built_weekly_by_hand_and_after_a_release_not_on_a_push_to_main():
    """Owner 2026-11-14: every merge to main built and published a new latest."""

    workflow = _publish_workflow()
    triggers = workflow[True]
    publish = " ".join(workflow["jobs"]["publish-ghcr"]["if"].split())
    refresh = workflow["jobs"]["refresh-latest"]

    assert triggers["push"] == {"tags": ["v*"]}
    assert triggers["schedule"] == [{"cron": "0 3 * * 1"}]
    assert "workflow_dispatch" in triggers
    assert "refs/heads/main' ||" not in publish
    assert "github.event_name == 'schedule'" in publish
    assert "(github.event_name == 'push' && startsWith(github.ref, 'refs/tags/'))" in publish
    assert "(github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main')" in publish
    assert refresh["needs"] == ["publish-ghcr"]
    assert refresh["if"] == "github.event_name == 'push' && startsWith(github.ref, 'refs/tags/')"
    assert refresh["permissions"] == {"actions": "write"}
    assert refresh["steps"][0]["run"] == 'gh workflow run docker-publish.yml --repo "${GITHUB_REPOSITORY}" --ref main'


def test_only_a_run_on_main_tags_latest():
    enables = [
        line.strip()
        for job in _publish_workflow()["jobs"].values()
        for step in job.get("steps", [])
        for line in str(step.get("with", {}).get("tags", "")).splitlines()
        if "value=latest" in line
    ]

    assert len(enables) == 3
    assert set(enables) == {"type=raw,value=latest,enable=${{ github.ref == 'refs/heads/main' }}"}


STABLE_WORKFLOW = ROOT / ".github" / "workflows" / "stable-tag.yml"


def _stable_workflow():
    return yaml.safe_load(STABLE_WORKFLOW.read_text(encoding="utf-8"))


def test_every_release_tag_asks_for_stable_once_its_images_are_tagged():
    move = _publish_workflow()["jobs"]["move-stable"]

    assert move["needs"] == ["publish-ghcr"]
    assert move["if"] == "github.event_name == 'push' && startsWith(github.ref, 'refs/tags/')"
    assert move["uses"] == "./.github/workflows/stable-tag.yml"
    assert "with" not in move
    assert move["permissions"] == {"contents": "read", "packages": "write"}


def test_only_the_stable_tag_workflow_moves_stable():
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        if path != STABLE_WORKFLOW:
            assert "value=stable" not in path.read_text(encoding="utf-8"), path.name


def test_stable_is_moved_by_a_release_run_or_by_hand_one_run_at_a_time():
    workflow = _stable_workflow()
    job = workflow["jobs"]["move-stable"]

    assert workflow[True] == {"workflow_call": None, "workflow_dispatch": None}
    assert workflow["permissions"] == {"contents": "read", "packages": "write"}
    assert job["name"].startswith("EMS ")
    assert job["concurrency"] == {"group": "ems-stable-tag", "cancel-in-progress": False}
    assert job["steps"][0]["with"] == {"ref": "${{ github.event.repository.default_branch }}"}
    assert job["steps"][-1]["run"] == (
        "set -euo pipefail\n"
        'python3 scripts/stable_tag.py | tee -a "${GITHUB_STEP_SUMMARY}"\n'
    )

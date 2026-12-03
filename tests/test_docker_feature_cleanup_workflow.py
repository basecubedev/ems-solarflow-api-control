# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Static contract for the feature-image cleanup workflow.

Deleting a feature branch must remove only that branch's `dev-<safe-ref>` image
tags. These assertions guard the trigger, the branch guard, both target
packages, and the tag-match safety rule.
"""

import base64
import json
import os
from pathlib import Path

from workflow_contract import fake_gh_calls, install_fake_gh, run_output_step

import pytest

pytestmark = [
    pytest.mark.contract,
]

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "docker-feature-cleanup.yml"


def _text():
    return WORKFLOW.read_text(encoding="utf-8")


def test_workflow_file_exists():
    assert WORKFLOW.is_file()


def test_triggered_by_delete_event():
    text = _text()
    assert "\non:\n  delete:" in text


def test_runs_only_for_branch_deletions():
    text = _text()
    assert "github.event.ref_type == 'branch'" in text


def test_sanitizes_deleted_ref():
    text = _text()
    # Same sanitization pipeline as the publish workflow.
    assert "tr '[:upper:]' '[:lower:]'" in text
    assert "sed 's#[^a-z0-9._-]#-#g'" in text
    assert 'feature_tag_prefix=dev-${safe_ref}-${ref_hash}' in text


def _prefix(tmp_path, ref):
    result, values = run_output_step(
        WORKFLOW,
        "Resolve feature tag prefix",
        cwd=ROOT,
        tmp_path=tmp_path,
        environ={"DELETED_REF": ref},
    )
    assert result.returncode == 0, result.stderr
    return values["feature_tag_prefix"]


def test_similarly_named_branches_have_unambiguous_cleanup_prefixes(tmp_path):
    short = _prefix(tmp_path / "short", "feature/foo")
    longer = _prefix(tmp_path / "long", "feature/foo-bar")
    assert short != longer
    assert not longer.startswith(short + "-")


def test_targets_both_packages():
    text = _text()
    assert 'delete_matching_versions "ems-solarflow-api-control"' in text
    assert 'delete_matching_versions "ems-solarflow-admin"' in text


def test_matches_only_feature_tag_prefix():
    text = _text()
    # Exact prefix or its `-<sha>` variants only; never a substring match.
    assert 'select(. == $p or startswith($p + "-"))' in text


def test_deletes_via_packages_rest_api():
    text = _text()
    assert 'PACKAGE_OWNER_TYPE: user' in text
    assert 'user) echo "/users/${OWNER}"' in text
    assert 'organization) echo "/orgs/${OWNER}"' in text
    assert 'packages_api /dev/null "${error_file}" --method DELETE "${endpoint}"' in text


PREFIX = "dev-feat-example-0123456789"
PACKAGES = ("ems-solarflow-admin", "ems-solarflow-api-control", "ems-solarflow-sources")
SERVER_ERROR = "gh: Server Error (HTTP 502)\n"


def _listing(package, versions, **extra):
    return {"match": f"/packages/container/{package}/versions", "json": versions, **extra}


def _version(version_id, *tags):
    return {"id": version_id, "metadata": {"container": {"tags": list(tags)}}}


def _delete_versions(tmp_path, responses, attempts="3"):
    work = tmp_path / "work"
    work.mkdir(parents=True)
    log = install_fake_gh(tmp_path / "bin", responses)
    result, _ = run_output_step(
        WORKFLOW,
        "Delete matching GHCR package versions",
        cwd=work,
        tmp_path=tmp_path,
        environ={
            "OWNER": "basecubedev",
            "PACKAGE_OWNER_TYPE": "user",
            "FEATURE_TAG_PREFIX": PREFIX,
            "API_ATTEMPTS": attempts,
            "API_RETRY_SECONDS": "0",
            "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
        },
    )
    return result, fake_gh_calls(log)


def _empty_listings():
    return [_listing(package, []) for package in PACKAGES]


def test_a_server_error_while_listing_is_asked_again(tmp_path):
    responses = [
        _listing("ems-solarflow-admin", None, exit=1, stderr=SERVER_ERROR, times=2),
        _listing("ems-solarflow-admin", [_version(11, PREFIX), _version(12, "latest")], times=1),
        {"match": "/packages/container/ems-solarflow-admin/versions/11", "method": "DELETE", "json": None},
        *_empty_listings(),
    ]

    result, calls = _delete_versions(tmp_path, responses)

    assert result.returncode == 0, result.stderr
    assert "HTTP 502 (attempt 1 of 3); asking again" in result.stderr
    assert "HTTP 502 (attempt 2 of 3); asking again" in result.stderr
    deletes = [call for call in calls if "DELETE" in call]
    assert [call[-1] for call in deletes] == ["/users/basecubedev/packages/container/ems-solarflow-admin/versions/11"]


def test_a_server_error_that_lasts_fails_after_the_attempts(tmp_path):
    responses = [_listing("ems-solarflow-admin", None, exit=1, stderr=SERVER_ERROR)]

    result, calls = _delete_versions(tmp_path, responses)

    assert result.returncode != 0
    assert "Unexpected GitHub Packages API failure while listing versions for ems-solarflow-admin" in result.stderr
    assert len(calls) == 3


def test_a_refusal_is_not_asked_again(tmp_path):
    responses = [_listing("ems-solarflow-admin", None, exit=1, stderr="gh: Forbidden (HTTP 403)\n")]

    result, calls = _delete_versions(tmp_path, responses)

    assert result.returncode != 0
    assert "ensure the GHCR package is linked" in result.stderr
    assert len(calls) == 1


def test_a_delete_answered_with_a_server_error_is_asked_again(tmp_path):
    responses = [
        _listing("ems-solarflow-admin", [_version(11, PREFIX)], times=1),
        {"match": "/versions/11", "method": "DELETE", "exit": 1, "stderr": SERVER_ERROR, "times": 1},
        {"match": "/versions/11", "method": "DELETE", "exit": 1, "stderr": "gh: Not Found (HTTP 404)\n"},
        *_empty_listings(),
    ]

    result, calls = _delete_versions(tmp_path, responses)

    assert result.returncode == 0, result.stderr
    assert "Version 11 in ems-solarflow-admin is already absent" in result.stdout
    assert sum("DELETE" in call for call in calls) == 2


def test_every_package_is_listed_page_by_page_before_and_after(tmp_path):
    result, calls = _delete_versions(tmp_path, _empty_listings())

    assert result.returncode == 0, result.stderr
    listings = [call for call in calls if "--paginate" in call]
    assert len(listings) == 2 * len(PACKAGES)
    assert {call[-3] for call in listings} == {f"/users/basecubedev/packages/container/{package}/versions" for package in PACKAGES}


def _remove_from_catalogue(tmp_path, responses):
    work = tmp_path / "work"
    work.mkdir(parents=True)
    (work / "scripts").symlink_to(ROOT / "scripts")
    log = install_fake_gh(tmp_path / "bin", responses)
    result, _ = run_output_step(
        WORKFLOW,
        "Remove branch from development build catalogue",
        cwd=work,
        tmp_path=tmp_path,
        environ={
            "CATALOGUE_BRANCH": "development-build-catalogue",
            "CATALOGUE_FILE": "development-builds.json",
            "FEATURE_TAG_PREFIX": PREFIX,
            "GITHUB_REPOSITORY": "basecubedev/ems-solarflow-api-control",
            "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
        },
    )
    return result, fake_gh_calls(log)


def _catalogue(*tags):
    content = json.dumps({"builds": [{"tag": tag} for tag in tags]}).encode()
    return {"sha": "abc", "content": base64.b64encode(content).decode()}


def test_a_server_error_on_the_catalogue_is_not_taken_for_a_missing_catalogue(tmp_path):
    responses = [
        {"match": "contents/development-builds.json?ref=", "exit": 1, "stderr": SERVER_ERROR, "times": 1},
        {"match": "contents/development-builds.json?ref=", "json": _catalogue(f"{PREFIX}-1", "dev-other-1")},
        {"match": "contents/development-builds.json", "method": "PUT", "json": {}},
    ]

    result, calls = _remove_from_catalogue(tmp_path, responses)

    assert result.returncode == 0, result.stderr
    assert "not provisioned" not in result.stdout
    assert any("PUT" in call for call in calls)


def test_a_missing_catalogue_has_nothing_to_remove(tmp_path):
    result, calls = _remove_from_catalogue(tmp_path, [])

    assert result.returncode == 0, result.stderr
    assert "Development catalogue is not provisioned; nothing to remove." in result.stdout
    assert len(calls) == 1


def test_a_refused_catalogue_read_fails_at_once(tmp_path):
    responses = [{"match": "contents/development-builds.json?ref=", "exit": 1, "stderr": "gh: Forbidden (HTTP 403)\n"}]

    result, calls = _remove_from_catalogue(tmp_path, responses)

    assert result.returncode != 0
    assert "HTTP 403" in result.stderr
    assert len(calls) == 1

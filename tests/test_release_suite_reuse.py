# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The release runs the full test suite only where CI has not passed it on the same commit.

``docker-publish.yml`` asks GitHub for a green push run of the CI workflow on
``main`` for the commit it checked out whose ``Repo full suite (<version>,
suite)`` jobs all passed; then it skips its own run of the suite, and otherwise
runs the same command as CI's full suite, spread over the runner's cores. Any
doubt (no run, a failed or skipped suite job, an API error) runs the suite, and
the weekly build always does: it installs the dependencies of that day.
"""

import os
from pathlib import Path

import pytest
import yaml
from workflow_contract import fake_gh_calls, install_fake_gh, run_output_step

pytestmark = [
    pytest.mark.contract,
]

ROOT = Path(__file__).resolve().parents[1]
PUBLISH_WORKFLOW = ROOT / ".github" / "workflows" / "docker-publish.yml"
CI_WORKFLOW = ROOT / ".github" / "workflows" / "simulated-regression-tests.yml"
STEP = "Find this commit's green CI full suite"
SUITE_STEP = "Run full test suite (excludes real-Docker e2e, covered by CI workflow)"
SHA = "c" * 40


def _publish_job():
    return yaml.safe_load(PUBLISH_WORKFLOW.read_text(encoding="utf-8"))["jobs"]["publish-ghcr"]


def _step(name):
    return next(step for step in _publish_job()["steps"] if step.get("name") == name)


def _ci_suite_job_names():
    job = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))["jobs"]["full-suite"]
    matrix = job["strategy"]["matrix"]
    return [
        job["name"].replace("${{ matrix.python-version }}", version).replace("${{ matrix.check }}", check)
        for version in matrix["python-version"]
        for check in matrix["check"]
    ]


def _run(tmp_path, responses, event="workflow_dispatch"):
    bin_dir = tmp_path / "bin"
    log = install_fake_gh(bin_dir, responses)
    git = bin_dir / "git"
    git.write_text(f"#!/bin/sh\n[ \"$*\" = 'rev-parse HEAD' ] && echo {SHA} && exit 0\nexit 1\n", encoding="utf-8")
    git.chmod(0o755)
    summary = tmp_path / "summary.md"
    env = dict(_step(STEP)["env"])
    env.pop("GH_TOKEN")
    result, outputs = run_output_step(
        PUBLISH_WORKFLOW,
        STEP,
        cwd=tmp_path,
        tmp_path=tmp_path,
        environ={
            **env,
            "GITHUB_REPOSITORY": "basecubedev/ems-solarflow-api-control",
            "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_STEP_SUMMARY": str(summary),
            "RUNNER_TEMP": str(tmp_path),
            "EVENT_NAME": event,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
        },
    )
    assert result.returncode == 0, result.stderr
    return outputs, fake_gh_calls(log), summary.read_text(encoding="utf-8") + result.stdout


def _run_of(run_id, **fields):
    return {"id": run_id, "head_sha": SHA, "head_branch": "main", "event": "push", "conclusion": "success", **fields}


def _runs(*runs):
    listed = [run if isinstance(run, dict) else _run_of(run) for run in runs]
    return {"match": "/actions/workflows/simulated-regression-tests.yml/runs?", "json": {"workflow_runs": listed}}


def _jobs(run_id, jobs):
    return {"match": f"/actions/runs/{run_id}/jobs", "json": {"jobs": [{"name": name, "conclusion": conclusion} for name, conclusion in jobs]}}


def _green(names):
    return [(name, "success") for name in names]


def test_a_commit_whose_ci_full_suite_passed_is_not_tested_again(tmp_path):
    outputs, calls, summary = _run(tmp_path, [_runs(7), _jobs(7, _green(_ci_suite_job_names()))])

    assert outputs == {"covered": "true"}
    query = calls[0][1]
    assert f"head_sha={SHA}" in query
    assert "branch=main" in query and "event=push" in query and "status=success" in query
    assert "https://github.com/basecubedev/ems-solarflow-api-control/actions/runs/7" in summary


@pytest.mark.parametrize(
    "responses",
    [
        pytest.param([_runs()], id="no green run"),
        pytest.param([_runs(7), _jobs(7, [("Repo python core (3.11)", "success")])], id="no full suite job"),
        pytest.param([_runs(7), _jobs(7, [("Repo full suite (3.11, suite)", "success"), ("Repo full suite (3.14, suite)", "skipped")])], id="a suite skipped"),
        pytest.param([_runs(7), _jobs(7, [("Repo full suite (3.11, suite)", "failure"), ("Repo full suite (3.14, suite)", "success")])], id="a suite failed"),
        pytest.param([_runs(_run_of(7, head_sha="d" * 40)), _jobs(7, _green(_ci_suite_job_names()))], id="another commit's run"),
        pytest.param([_runs(_run_of(7, head_branch="feat/x")), _jobs(7, _green(_ci_suite_job_names()))], id="another branch's run"),
        pytest.param([_runs(_run_of(7, event="pull_request")), _jobs(7, _green(_ci_suite_job_names()))], id="a pull request's run"),
        pytest.param([_runs(_run_of(7, conclusion="failure")), _jobs(7, _green(_ci_suite_job_names()))], id="a failed run"),
    ],
)
def test_any_doubt_runs_the_suite_here(tmp_path, responses):
    outputs, _calls, summary = _run(tmp_path, responses)

    assert outputs == {"covered": "false"}
    assert "the full test suite runs here" in summary


@pytest.mark.parametrize("failing", ["/runs?", "/actions/runs/7/jobs"])
def test_an_api_error_is_named_and_runs_the_suite(tmp_path, failing):
    error = {"match": failing, "exit": 1, "json": {"message": "Server Error", "status": "502"}, "stderr": "gh: Server Error (HTTP 502)\n"}
    outputs, calls, summary = _run(tmp_path, [error, _runs(7), _jobs(7, _green(_ci_suite_job_names()))])

    assert outputs == {"covered": "false"}
    assert "::warning::" in summary and "gh: Server Error (HTTP 502)" in summary
    assert len(calls) == (1 if failing == "/runs?" else 2)


def test_jobs_read_up_to_a_failing_page_do_not_count(tmp_path):
    partial = {"match": "/actions/runs/7/jobs", "exit": 1, "text": "success\nsuccess\n", "stderr": "gh: Server Error (HTTP 502)\n"}
    outputs, _calls, summary = _run(tmp_path, [_runs(7), partial])

    assert outputs == {"covered": "false"}
    assert "The jobs of CI run 7 could not be read" in summary


def test_the_weekly_build_always_runs_the_suite(tmp_path):
    outputs, calls, summary = _run(tmp_path, [_runs(7), _jobs(7, _green(_ci_suite_job_names()))], event="schedule")

    assert outputs == {"covered": "false"}
    assert calls == []
    assert "The weekly build tests the dependencies it installs today" in summary


def test_only_the_suite_jobs_have_to_pass(tmp_path):
    jobs = [(name, "skipped" if name.endswith(", deprecations)") else "success") for name in _ci_suite_job_names()]
    outputs, _calls, _summary = _run(tmp_path, [_runs(7), _jobs(7, jobs)])

    assert outputs == {"covered": "true"}


def test_a_later_green_run_of_the_same_commit_is_found(tmp_path):
    outputs, _calls, _summary = _run(
        tmp_path,
        [_runs(7, 8), _jobs(7, [("Repo full suite (3.11, suite)", "cancelled")]), _jobs(8, _green(_ci_suite_job_names()))],
    )

    assert outputs == {"covered": "true"}


def test_the_suite_step_runs_unless_covered_and_runs_what_ci_runs():
    ci_job = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))["jobs"]["full-suite"]
    ci_suite = next(step for step in ci_job["steps"] if step.get("if") == "matrix.check == 'suite'")
    suite = _step(SUITE_STEP)
    names = [step.get("name") for step in _publish_job()["steps"]]

    assert names.index(STEP) < names.index(SUITE_STEP)
    for name in (SUITE_STEP, "Install the filesystem tools the fixtures build with", "Install zsh for the shell completion tests"):
        assert _step(name)["if"] == "steps.ci-suite.outputs.covered != 'true'"
    assert suite["run"].strip() == ci_suite["run"].strip()
    assert "-n auto" in suite["run"]


def test_the_ci_run_asked_for_is_the_push_to_main_that_runs_the_full_suite():
    workflow = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))
    triggers = workflow.get("on", workflow.get(True))

    assert _step(STEP)["env"]["CI_WORKFLOW"] == CI_WORKFLOW.name
    assert triggers["push"]["branches"] == ["main"]
    assert workflow["jobs"]["full-suite"]["if"] == "github.event_name == 'push'"
    assert "suite" in workflow["jobs"]["full-suite"]["strategy"]["matrix"]["check"]


def test_the_job_may_read_the_ci_runs():
    workflow = yaml.safe_load(PUBLISH_WORKFLOW.read_text(encoding="utf-8"))
    permissions = _publish_job().get("permissions", workflow["permissions"])

    assert permissions.get("actions") == "read"

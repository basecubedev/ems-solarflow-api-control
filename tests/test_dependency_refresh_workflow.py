# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Contracts for ``.github/workflows/dependency-refresh.yml``.

The workflow pushes what a Dependabot update makes onto the Dependabot branch.
Three lists have to agree for that to be complete: the directories the Vite
configs and the brand tool write into, the directories the browser job
compares after its own build, and the paths the push job accepts. The push job holds a deploy key, so
the tests also hold it to running no action and none of the updated packages'
code, to rewriting the inventory and the bundles' copyright years itself, and
to staging nothing from the build but plain regular files in those directories.
"""

import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

pytestmark = [pytest.mark.contract]

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "dependency-refresh.yml"
BROWSER_WORKFLOW = ROOT / ".github" / "workflows" / "playwright-e2e.yml"
INVENTORY = "THIRD_PARTY_LICENSES.md"
_OUT_DIR = re.compile(r'outDir:\s*resolve\(ROOT,\s*"([^"]+)"\)')
_BRAND_DIR = re.compile(r'export const BRAND_DIR = resolve\(ROOT, "([^"]+)"\)')
_SECRET = re.compile(r"secrets\.([A-Z0-9_]+)")
_STAGE_STEP = "Stage only the build output"


def workflow():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def step(job, name):
    return next(entry for entry in job["steps"] if entry.get("name") == name)


# Vite outputs that are never committed, with the reason: a Dependabot update
# has nothing of theirs to push.
NOT_COMMITTED = {
    "build/dashboard-demo": "the documentation website's dashboard demo, built by the docs-site workflows",
}


def vite_directories():
    found = set()
    for config in sorted((ROOT / "frontend").glob("*/vite.config.js")):
        found.update(_OUT_DIR.findall(config.read_text(encoding="utf-8")))
    return found


def build_directories():
    """The Vite outputs that are committed beside their sources."""

    return vite_directories() - set(NOT_COMMITTED)


def generated_directories():
    """The build directories and the brand directory, which a Lucide update draws again."""

    tool = (ROOT / "tools" / "build_brand_assets.mjs").read_text(encoding="utf-8")
    return build_directories() | set(_BRAND_DIR.findall(tool))


def test_the_vite_configs_name_the_three_modern_builds():
    assert build_directories() == {"dashboard/static/modern", "admin/static/modern", "appliance/static/modern"}


def test_every_vite_output_left_out_is_one_git_ignores():
    assert set(NOT_COMMITTED) <= vite_directories()
    for directory in NOT_COMMITTED:
        assert subprocess.run(["git", "check-ignore", "-q", directory], cwd=ROOT).returncode == 0, directory


def test_the_build_job_collects_every_generated_directory():
    run = step(workflow()["jobs"]["build"], "Collect the build output")["run"]
    added = next(line for line in run.splitlines() if "git add" in line).split(" -- ", 1)[1].split()

    assert generated_directories() == build_directories() | {"docs/assets/brand"}
    assert sorted(added) == sorted(generated_directories())


def test_the_build_job_draws_the_brand_assets_again_only_when_they_differ_from_the_icons():
    """Chromium renders the PNG files; it is installed only when an SVG no longer matches what Lucide draws."""

    steps = workflow()["jobs"]["build"]["steps"]
    names = [entry.get("name") for entry in steps]
    compare = step({"steps": steps}, "Compare the brand assets with the Lucide icons")
    install = step({"steps": steps}, "Install Playwright browser")
    draw = step({"steps": steps}, "Draw the brand assets again")

    assert "node tools/build_brand_assets.mjs --check" in compare["run"]
    assert 'echo "stale=true" >> "$GITHUB_OUTPUT"' in compare["run"]
    assert install["uses"] == "./.github/actions/playwright-browsers"
    assert install["with"] == {"browsers": "chromium"}
    assert install["if"] == draw["if"] == "steps.brand.outputs.stale == 'true'"
    assert install["continue-on-error"] is True
    assert "if ! node tools/build_brand_assets.mjs; then" in draw["run"]
    assert "git checkout -- docs/assets/brand" in draw["run"]
    assert "git clean -fdq -- docs/assets/brand" in draw["run"]
    assert "continue-on-error" not in draw
    order = [names.index(name) for name in ("Install Node dependencies", compare["name"], install["name"], draw["name"], "Collect the build output")]
    assert order == sorted(order)


def test_the_push_job_accepts_exactly_the_generated_directories():
    run = step(workflow()["jobs"]["push"], _STAGE_STEP)["run"]
    cases = [line.strip().removesuffix(") ;;") for line in run.splitlines() if line.strip().endswith(") ;;")]
    patterns = [pattern.strip() for case in cases for pattern in case.split("|")]
    accepted = {re.sub(r"/\*(?:\.[a-z]+)?$", "", pattern) for pattern in patterns}

    assert sorted(accepted) == sorted(generated_directories())
    assert [pattern for pattern in patterns if pattern.startswith("docs/")] == [
        "docs/assets/brand/*.svg",
        "docs/assets/brand/*.png",
        "docs/assets/brand/*.ico",
    ]


def test_the_push_job_writes_the_inventory_itself_with_the_isolated_checker():
    run = step(workflow()["jobs"]["push"], "Rewrite the inventory's Version cells and optional platform packages")["run"]

    assert "python3 -I tools/check_third_party_licenses.py --fix-optional-platform --fix-versions" in run
    assert "git add -- THIRD_PARTY_LICENSES.md" in run


def test_the_push_job_moves_the_bundles_copyright_years_itself():
    """Svelte moves its year each January; the bundles' annotation follows the licenses.json the build wrote."""

    run = step(workflow()["jobs"]["push"], "Move the bundles' copyright years in REUSE.toml")["run"]

    assert "python3 -I tools/reuse_bundle_holders.py --fix" in run
    assert "git add -- REUSE.toml" in run


def test_the_browser_job_compares_every_build_directory():
    steps = yaml.safe_load(BROWSER_WORKFLOW.read_text(encoding="utf-8"))["jobs"]["playwright-dashboard"]["steps"]
    run = step({"steps": steps}, "Check the Modern builds")["run"]
    compared = next(line for line in run.splitlines() if "git diff --exit-code" in line).split(" -- ", 1)[1].split()

    assert "npm run build:modern" in run
    assert sorted(compared) == sorted(build_directories())


def test_build_modern_runs_every_modern_build_once():
    scripts = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["scripts"]
    builds = sorted(name for name in scripts if re.fullmatch(r"build:[a-z]+-modern", name))

    assert builds == ["build:admin-modern", "build:appliance-modern", "build:dashboard-modern"]
    assert sorted(re.findall(r"npm run (\S+)", scripts["build:modern"])) == builds
    assert "npm run build:modern" in step(workflow()["jobs"]["build"], "Build the Modern front ends")["run"]


def test_the_build_job_holds_no_secret_and_no_write_permission():
    job = workflow()["jobs"]["build"]

    assert job["permissions"] == {"contents": "read"}
    assert not _SECRET.search(json.dumps(job))
    assert step(job, "Check out the Dependabot commit")["with"]["persist-credentials"] is False


def test_the_push_job_runs_no_action_and_none_of_the_updated_code():
    job = workflow()["jobs"]["push"]
    runs = "\n".join(entry.get("run", "") for entry in job["steps"])
    interpreters = re.findall(r"\b(?:npm|npx|node|pip|python3?)\b.*", runs)

    assert job["permissions"] == {"actions": "read", "contents": "read"}
    assert [entry["name"] for entry in job["steps"] if "uses" in entry] == []
    assert interpreters == [
        "python3 -I tools/check_third_party_licenses.py --fix-optional-platform --fix-versions; then",
        "python3 -I tools/reuse_bundle_holders.py --fix; then",
        "python3 -I tools/bundled_influxdb.py --sync",
    ]


def test_the_push_job_carries_the_bundled_influxdb_pin_into_every_copy():
    """Dependabot moves the pin alone; a copy the push does not stage stays behind."""

    import importlib.util

    spec = importlib.util.spec_from_file_location("bundled_influxdb", ROOT / "tools" / "bundled_influxdb.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    run = step(workflow()["jobs"]["push"], "Carry the bundled InfluxDB pin into its copies")["run"]
    staged = next(line for line in run.splitlines() if "git add" in line).split(" -- ", 1)[1].split()

    assert "python3 -I tools/bundled_influxdb.py --sync" in run
    assert sorted(staged) == sorted((*tool.COMPOSE_COPIES, tool.INVENTORY))


def test_only_a_dependabot_pull_request_starts_the_refresh():
    document = workflow()
    build = document["jobs"]["build"]

    assert document["permissions"] == {}
    assert "${{ github.actor }}" in document["concurrency"]["group"]
    assert "github.actor == 'dependabot[bot]'" in build["if"]
    assert "github.event.pull_request.user.login == 'dependabot[bot]'" in build["if"]
    assert "head.repo.full_name == github.repository" in build["if"]
    assert document["jobs"]["push"]["needs"] == "build"


def test_the_push_never_overwrites_a_newer_dependabot_commit():
    push = step(workflow()["jobs"]["push"], "Commit and push onto the Dependabot branch")["run"]
    command = next(line for line in push.splitlines() if "git push" in line)

    assert "--force" not in command and '"+' not in command and " +" not in command
    assert "dependabot/*)" in push


def test_the_secret_the_workflow_reads_is_the_one_the_documentation_names():
    push = workflow()["jobs"]["push"]
    secrets = set(_SECRET.findall(WORKFLOW.read_text(encoding="utf-8")))
    readers = [entry["name"] for entry in push["steps"] if _SECRET.search(json.dumps(entry))]
    docs = (ROOT / "docs" / "developer" / "ci-release.md").read_text(encoding="utf-8")

    assert secrets == {"DEPENDENCY_REFRESH_KEY"}
    assert readers == ["Check out the Dependabot commit with the deploy key"]
    assert "`DEPENDENCY_REFRESH_KEY`" in docs


# --- the push job's path guard, run against real patches ---------------------


def git(cwd, *arguments):
    return subprocess.run(["git", *arguments], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def checkout(tmp_path):
    """A repository with a build file, the inventory and a file the refresh must never touch."""

    origin = tmp_path / "origin"
    (origin / "admin" / "static" / "modern").mkdir(parents=True)
    (origin / "admin" / "static" / "modern" / "admin.js").write_text("old\n", encoding="utf-8")
    (origin / INVENTORY).write_text("inventory\n", encoding="utf-8")
    (origin / "README.md").write_text("readme\n", encoding="utf-8")
    git(tmp_path, "init", "-q", "-b", "main", str(origin))
    git(origin, "add", "--all")
    git(origin, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "base")
    git(tmp_path, "clone", "-q", str(origin), "work")
    git(tmp_path, "clone", "-q", str(origin), "target")
    return tmp_path


def make_patch(root, change):
    work = root / "work"
    change(work)
    git(work, "add", "--all")
    patch = root / "dependency-refresh.patch"
    patch.write_text(git(work, "diff", "--cached", "--binary", "--full-index"), encoding="utf-8")
    return patch


def stage(root, patch):
    run = step(workflow()["jobs"]["push"], _STAGE_STEP)["run"]
    return subprocess.run(
        ["bash", "-c", run],
        cwd=root / "target",
        env={"PATCH": str(patch), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_guard_stages_a_changed_and_a_new_build_file(checkout):
    def change(work):
        (work / "admin" / "static" / "modern" / "admin.js").write_text("new\n", encoding="utf-8")
        (work / "admin" / "static" / "modern" / "chunk.js").write_text("chunk\n", encoding="utf-8")

    result = stage(checkout, make_patch(checkout, change))

    assert result.returncode == 0, result.stdout + result.stderr
    assert git(checkout / "target", "diff", "--cached", "--name-only").split() == [
        "admin/static/modern/admin.js",
        "admin/static/modern/chunk.js",
    ]
    assert (checkout / "target" / "admin" / "static" / "modern" / "admin.js").read_text(encoding="utf-8") == "new\n"
    assert (checkout / "target" / "admin" / "static" / "modern" / "chunk.js").read_text(encoding="utf-8") == "chunk\n"


def test_the_guard_stages_a_brand_file_drawn_again(checkout):
    def change(work):
        (work / "docs" / "assets" / "brand" / "chat").mkdir(parents=True)
        (work / "docs" / "assets" / "brand" / "chat" / "welcome-128.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\xff")

    result = stage(checkout, make_patch(checkout, change))

    assert result.returncode == 0, result.stdout + result.stderr
    assert git(checkout / "target", "diff", "--cached", "--name-only").split() == ["docs/assets/brand/chat/welcome-128.png"]


def test_the_stage_step_writes_the_patch_to_the_working_tree_only_after_every_check():
    run = step(workflow()["jobs"]["push"], _STAGE_STEP)["run"]
    lines = [line.strip() for line in run.splitlines()]

    assert lines.count('git apply "$PATCH"') == 1
    assert lines.index('git apply --cached "$PATCH"') < lines.index('git apply "$PATCH"')
    assert max(index for index, line in enumerate(lines) if line == "exit 1") < lines.index('git apply "$PATCH"')


def test_the_guard_refuses_a_brand_file_no_drawing_writes(checkout):
    def change(work):
        (work / "docs" / "assets" / "brand").mkdir(parents=True)
        (work / "docs" / "assets" / "brand" / "welcome.js").write_text("alert(1)\n", encoding="utf-8")

    result = stage(checkout, make_patch(checkout, change))

    assert result.returncode != 0
    assert "docs/assets/brand/welcome.js" in result.stdout


def test_the_push_job_moves_a_year_the_build_s_licenses_json_moved(tmp_path):
    """The REUSE step reads the licenses.json the patch brings, not the Dependabot commit's own."""

    from tests.test_reuse_bundle_holders import write_root

    (tmp_path / "origin").mkdir()
    origin = write_root(tmp_path / "origin", svelte="2016-2025 Svelte Contributors")
    (origin / "tools").mkdir()
    (origin / "tools" / "reuse_bundle_holders.py").write_bytes((ROOT / "tools" / "reuse_bundle_holders.py").read_bytes())
    git(tmp_path, "init", "-q", "-b", "main", str(origin))
    git(origin, "add", "--all")
    git(origin, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "base")
    git(tmp_path, "clone", "-q", str(origin), "work")
    git(tmp_path, "clone", "-q", str(origin), "target")

    def change(work):
        for listed in work.glob("*/static/modern/licenses.json"):
            listed.write_text(listed.read_text(encoding="utf-8").replace("2016-2025", "2016-2026"), encoding="utf-8")

    staged = stage(tmp_path, make_patch(tmp_path, change))
    moved = subprocess.run(
        ["bash", "-c", step(workflow()["jobs"]["push"], "Move the bundles' copyright years in REUSE.toml")["run"]],
        cwd=tmp_path / "target",
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )

    assert staged.returncode == 0, staged.stdout + staged.stderr
    assert moved.returncode == 0, moved.stdout + moved.stderr
    reuse = git(tmp_path / "target", "show", ":REUSE.toml")
    assert reuse.count('"2016-2026 Svelte Contributors"') == 2
    assert reuse.count('"2016-2025 Svelte Contributors"') == 1


def test_the_guard_stages_nothing_when_the_build_changed_nothing(checkout):
    result = stage(checkout, checkout / "absent.patch")

    assert result.returncode == 0, result.stdout + result.stderr
    assert git(checkout / "target", "diff", "--cached", "--name-only") == ""


@pytest.mark.parametrize(
    "outside",
    [INVENTORY, "README.md"],
)
def test_the_guard_refuses_a_file_outside_the_build_output(checkout, outside):
    def change(work):
        (work / "admin" / "static" / "modern" / "admin.js").write_text("new\n", encoding="utf-8")
        (work / outside).write_text("changed by a package\n", encoding="utf-8")

    result = stage(checkout, make_patch(checkout, change))

    assert result.returncode != 0
    assert outside in result.stdout


@pytest.mark.parametrize("name", [".gitattributes", "assets/.hidden.js", "odd name.js"])
def test_the_guard_refuses_a_name_no_build_writes(checkout, name):
    def change(work):
        target = work / "admin" / "static" / "modern" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("planted\n", encoding="utf-8")

    result = stage(checkout, make_patch(checkout, change))

    assert result.returncode != 0
    assert "no plain build file name" in result.stdout


@pytest.mark.parametrize("mode", ["symlink", "executable"])
def test_the_guard_refuses_anything_but_a_regular_file(checkout, mode):
    def change(work):
        target = work / "admin" / "static" / "modern" / "planted"
        if mode == "symlink":
            target.symlink_to("../../../README.md")
        else:
            target.write_text("#!/bin/sh\n", encoding="utf-8")
            target.chmod(0o755)

    result = stage(checkout, make_patch(checkout, change))

    assert result.returncode != 0
    assert "file mode" in result.stdout

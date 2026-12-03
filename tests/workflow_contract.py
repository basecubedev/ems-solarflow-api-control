# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Helpers for executing small GitHub Actions ``run`` steps as contracts."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path


def extract_run_step(workflow: Path, step_name: str) -> str:
    lines = workflow.read_text(encoding="utf-8").splitlines()
    marker = f"- name: {step_name}"
    start = next(
        index for index, line in enumerate(lines) if line.strip() == marker
    )
    run_index = next(
        index
        for index in range(start + 1, len(lines))
        if lines[index].strip() == "run: |"
    )
    run_indent = len(lines[run_index]) - len(lines[run_index].lstrip())
    body: list[str] = []
    for line in lines[run_index + 1 :]:
        if line.strip():
            indent = len(line) - len(line.lstrip())
            if indent <= run_indent:
                break
        body.append(line)
    return textwrap.dedent("\n".join(body)) + "\n"


def run_output_step(
    workflow: Path,
    step_name: str,
    *,
    cwd: Path,
    tmp_path: Path,
    environ: dict[str, str],
) -> tuple[subprocess.CompletedProcess, dict[str, str]]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    output = tmp_path / "github-output.txt"
    env = {**os.environ, **environ, "GITHUB_OUTPUT": str(output)}
    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", extract_run_step(workflow, step_name)],
        cwd=cwd,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    values: dict[str, str] = {}
    if output.is_file():
        for line in output.read_text(encoding="utf-8").splitlines():
            key, separator, value = line.partition("=")
            if separator:
                values[key] = value
    return result, values


_FAKE_GH = """#!{python}
import json
import subprocess
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
args = sys.argv[1:]
with open(here / "gh-calls.jsonl", "a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")
if not args or args[0] != "api":
    sys.exit(2)
endpoint = None
method = "GET"
jq = None
rest = args[1:]
index = 0
while index < len(rest):
    arg = rest[index]
    if arg in ("--jq", "-q"):
        jq = rest[index + 1]
        index += 2
    elif arg in ("--method", "-X"):
        method = rest[index + 1]
        index += 2
    elif arg in ("-f", "-F", "--field", "--raw-field", "-H", "--header"):
        index += 2
    elif arg.startswith("-"):
        index += 1
    else:
        endpoint = endpoint or arg
        index += 1
responses = json.loads((here / "gh-responses.json").read_text(encoding="utf-8"))
used_path = here / "gh-used.json"
used = json.loads(used_path.read_text(encoding="utf-8")) if used_path.exists() else {{}}
for number, response in enumerate(responses):
    if response["match"] not in (endpoint or "") or response.get("method", "GET") != method:
        continue
    times = response.get("times")
    if times is not None and used.get(str(number), 0) >= times:
        continue
    used[str(number)] = used.get(str(number), 0) + 1
    used_path.write_text(json.dumps(used), encoding="utf-8")
    sys.stderr.write(response.get("stderr", ""))
    sys.stdout.write(response.get("text", ""))
    if "json" in response:
        body = json.dumps(response["json"])
        if jq is not None and response.get("exit", 0) == 0:
            body = subprocess.run(["jq", "-rc", jq], input=body, text=True, capture_output=True, check=True).stdout
        sys.stdout.write(body)
    sys.exit(response.get("exit", 0))
sys.stderr.write("gh: Not Found (HTTP 404)\\n")
sys.exit(1)
"""


def install_fake_gh(bin_dir: Path, responses: list[dict]) -> Path:
    """A ``gh`` in ``bin_dir`` that answers ``gh api`` calls from ``responses``; the path of its call log.

    A response answers a call whose endpoint contains its ``match`` and whose
    method is its ``method`` (``GET`` unless named), with its ``text`` as is,
    its ``json`` (passed through the real ``jq -rc`` where the call asks
    ``--jq``), ``stderr`` and ``exit``; one with ``times`` answers that many calls and then gives way to
    the next that matches. A call nothing answers gets an HTTP 404. The log
    holds one JSON list of arguments per call.
    """

    bin_dir.mkdir(parents=True, exist_ok=True)
    gh = bin_dir / "gh"
    gh.write_text(_FAKE_GH.format(python=sys.executable), encoding="utf-8")
    gh.chmod(0o755)
    (bin_dir / "gh-responses.json").write_text(json.dumps(responses), encoding="utf-8")
    return bin_dir / "gh-calls.jsonl"


def fake_gh_calls(log: Path) -> list[list[str]]:
    """The arguments of each call the fake ``gh`` was given, in order."""

    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line]

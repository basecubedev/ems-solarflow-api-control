# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""This checkout's control loop does what another version of it does, cycle for cycle, and the net that says so notices a change.

The harness of ``tests/golden/control_harness.py`` runs twice per scenario:
once over this checkout's ``ems`` and once over a copy of ``ems`` taken from
the base revision (``EMS_EQUIVALENCE_BASE``, by default where this branch
leaves ``origin/main``), the instrument the same both times. Every built-in
scenario and the generated ones (``EMS_EQUIVALENCE_SEEDS``, ``1-40`` by
default; ``1-1000`` for a thorough run) must leave the same trace: every
request, log record, control snapshot, dashboard and InfluxDB record and
history decision of every cycle, and the shutdown. A departure names its
cycle and the part of the record that differs.

The net is proved sensitive by running it against copies of ``ems`` with one
small change each: a watt more in a write, a renamed log event, a snapshot
field read from the wrong quantity. Each must be noticed.
"""

import json
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden"))

import control_harness  # noqa: E402

pytestmark = [pytest.mark.integration, pytest.mark.power_control, pytest.mark.simulation, pytest.mark.slow]

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCENARIOS = [candidate["name"] for candidate in control_harness.builtin_scenarios()]


def _seeds():
    spec = os.environ.get("EMS_EQUIVALENCE_SEEDS", "1-40")
    seeds = []
    for part in spec.split(","):
        first, _, last = part.strip().partition("-")
        seeds.extend(range(int(first), int(last or first) + 1))
    return seeds


def _git(*arguments):
    return subprocess.run(["git", "-C", ROOT, *arguments], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture(scope="session")
def baseline_root(tmp_path_factory):
    revision = os.environ.get("EMS_EQUIVALENCE_BASE")
    try:
        if not revision:
            revision = _git("merge-base", "HEAD", "origin/main")
        sha = _git("rev-parse", f"{revision}^{{commit}}")
    except (OSError, subprocess.CalledProcessError) as exc:
        pytest.skip(f"no base revision to compare with: {exc}")
    cache = os.path.join(os.environ.get("TMPDIR") or str(tmp_path_factory.getbasetemp()), f"ems-equivalence-{sha[:12]}")
    if not os.path.isdir(os.path.join(cache, "ems")):
        staging = f"{cache}.partial-{os.getpid()}"
        shutil.rmtree(staging, ignore_errors=True)
        os.makedirs(staging)
        archive = subprocess.run(
            ["git", "-C", ROOT, "archive", sha, "ems", "config", "dashboard", ":(exclude)dashboard/static"],
            capture_output=True, check=True,
        ).stdout
        subprocess.run(["tar", "-x", "-C", staging], input=archive, check=True)
        try:
            os.rename(staging, cache)
        except OSError:
            shutil.rmtree(staging, ignore_errors=True)
    return cache


def departures(expected, actual):
    """The parts of the first record in which ``actual`` departs from ``expected``, and a message naming them; ``([], None)`` when none does."""

    left, right = expected["trace"], actual["trace"]
    for want, got in zip(left, right):
        if want == got:
            continue
        parts = [key for key in sorted(set(want) | set(got)) if want.get(key) != got.get(key)]
        lines = []
        for key in parts:
            want_value, got_value = want.get(key), got.get(key)
            if isinstance(want_value, list) and isinstance(got_value, list):
                index = next((i for i, (a, b) in enumerate(zip(want_value, got_value)) if a != b), min(len(want_value), len(got_value)))
                lines.append(f"  {key}[{index}] of {len(want_value)}/{len(got_value)}: expected {json.dumps(want_value[index:index + 1])[:600]} got {json.dumps(got_value[index:index + 1])[:600]}")
                continue
            want_text = json.dumps(want.get(key), sort_keys=True)
            got_text = json.dumps(got.get(key), sort_keys=True)
            at = next((i for i, (a, b) in enumerate(zip(want_text, got_text)) if a != b), min(len(want_text), len(got_text)))
            lines.append(f"  {key}: expected ...{want_text[max(0, at - 120):at + 200]}... got ...{got_text[max(0, at - 120):at + 200]}...")
        return parts, f"cycle {want.get('c')} departs in {', '.join(parts)}:\n" + "\n".join(lines)
    if len(left) != len(right):
        return ["length"], f"{len(left)} records expected, {len(right)} recorded"
    return [], None


def first_departure(expected, actual):
    """Where ``actual`` departs from ``expected``, as a message, or None."""

    return departures(expected, actual)[1]


def _run(arguments, workdir, ems_first=None):
    return control_harness.run_in_process(arguments, str(workdir), ems_first=ems_first)


@pytest.mark.parametrize("name", SCENARIOS)
def test_a_built_in_scenario_runs_as_on_the_base_revision(name, baseline_root, tmp_path):
    base = _run(["--scenario", name], tmp_path / "base", ems_first=baseline_root)
    here = _run(["--scenario", name], tmp_path / "here")

    assert first_departure(base, here) is None


@pytest.mark.parametrize("seed", _seeds())
def test_a_generated_scenario_runs_as_on_the_base_revision(seed, baseline_root, tmp_path):
    base = _run(["--seed", str(seed)], tmp_path / "base", ems_first=baseline_root)
    here = _run(["--seed", str(seed)], tmp_path / "here")

    assert first_departure(base, here) is None


MUTATIONS = [
    ("a watt more in an output write", '{"outputLimit": int(value)}', '{"outputLimit": int(value) + 1}', "discharge_evening", "w"),
    ("a watt more in a charge write", '"inputLimit": abs(target_w),', '"inputLimit": abs(target_w) + 1,', "ac_charge_surplus", "w"),
    ("a renamed log event", '"write_soc_limits",', '"write_soc_limitz",', "discharge_evening", "logs"),
    ("a snapshot field from the wrong quantity", '"battery_discharge_w": _number(getattr(state, "pack_in", None)),', '"battery_discharge_w": _number(getattr(state, "pack_out", None)),', "discharge_evening", "status"),
]


def _mutated_copy(target, needle, replacement):
    shutil.copytree(os.path.join(ROOT, "ems"), os.path.join(target, "ems"), ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(os.path.join(ROOT, "config"), os.path.join(target, "config"))
    hits = []
    for folder, _dirs, files in os.walk(os.path.join(target, "ems")):
        for file_name in files:
            if file_name.endswith(".py"):
                path = os.path.join(folder, file_name)
                with open(path, encoding="utf-8") as handle:
                    text = handle.read()
                if needle in text:
                    hits.append((path, text))
    assert len(hits) == 1 and hits[0][1].count(needle) == 1, f"{needle!r} must occur once in ems, found {len(hits)} files"
    path, text = hits[0]
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text.replace(needle, replacement))


@pytest.mark.parametrize("label, needle, replacement, scenario, part", MUTATIONS, ids=[mutation[0] for mutation in MUTATIONS])
def test_the_net_notices_a_small_change(label, needle, replacement, scenario, part, tmp_path):
    mutated = tmp_path / "mutated"
    _mutated_copy(str(mutated), needle, replacement)
    here = _run(["--scenario", scenario], tmp_path / "here")
    changed = _run(["--scenario", scenario], tmp_path / "changed", ems_first=str(mutated))

    parts, departure = departures(here, changed)
    assert departure is not None, f"{label} went unnoticed"
    assert part in parts, departure
    golden = control_harness.golden_summary(changed)
    with open(os.path.join(control_harness.GOLDEN_DIR, f"{scenario}.json"), encoding="utf-8") as handle:
        assert golden["digest"] != json.load(handle)["digest"]

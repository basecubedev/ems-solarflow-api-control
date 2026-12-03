# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Admin reads the host's time zone through Docker and leaves it for the EMS."""

import subprocess
from types import SimpleNamespace

import pytest

from admin import host_zone
from ems import time_zone

pytestmark = pytest.mark.unit


def answering(stdout, returncode=0):
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")

    run.calls = calls
    return run


def test_the_host_is_asked_read_only_without_network_pull_or_root():
    argv = host_zone.host_zone_command("admin-image")

    assert argv[:3] == ["docker", "run", "--rm"]
    assert "type=bind,src=/etc,dst=/host-etc,readonly" in argv
    for flag, value in (("--pull", "never"), ("--network", "none"), ("--user", "65534:65534")):
        assert argv[argv.index(flag) + 1] == value
    assert argv[argv.index("-c") - 1] == "admin-image"


@pytest.mark.parametrize(
    ("stdout", "zone"),
    [
        ("Europe/Berlin\n\n--ems-localtime--\n/usr/share/zoneinfo/Europe/Berlin\n", "Europe/Berlin"),
        ("\n--ems-localtime--\n/usr/share/zoneinfo/America/New_York\n", "America/New_York"),
        ("\n--ems-localtime--\n", None),
        ("Europe/Berlin\n", None),
    ],
)
def test_the_zone_is_the_hosts_timezone_file_else_its_localtime_link(stdout, zone):
    assert host_zone.read_host_zone_through_docker("img", run=answering(stdout)) == zone


def test_a_failing_docker_says_nothing():
    def missing(argv, **kwargs):
        raise FileNotFoundError("docker")

    def slow(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, 1)

    assert host_zone.read_host_zone_through_docker("img", run=missing) is None
    assert host_zone.read_host_zone_through_docker("img", run=slow) is None
    assert host_zone.read_host_zone_through_docker("img", run=answering("Europe/Berlin\n--ems-localtime--\n", 125)) is None


def test_the_zone_is_left_for_the_ems_and_rewritten_only_when_it_changes(tmp_path):
    run = answering("Europe/Berlin\n\n--ems-localtime--\n")

    assert host_zone.record_from_docker(tmp_path, "img", run=run) == "Europe/Berlin"
    assert time_zone.read_host_zone(tmp_path) == "Europe/Berlin"
    written = (tmp_path / time_zone.HOST_ZONE_FILENAME).stat().st_mtime_ns

    assert host_zone.record_host_zone(tmp_path, "Europe/Berlin") is False
    assert (tmp_path / time_zone.HOST_ZONE_FILENAME).stat().st_mtime_ns == written
    assert host_zone.record_host_zone(tmp_path, "Europe/Paris") is True
    assert time_zone.chosen_zone({}, tmp_path) == ("Europe/Paris", "host")


def test_an_unanswered_question_leaves_the_last_zone_and_a_missing_data_directory_alone(tmp_path):
    (tmp_path / time_zone.HOST_ZONE_FILENAME).write_text("Europe/Berlin\n")

    assert host_zone.record_from_docker(tmp_path, "img", run=answering("", 1)) is None
    assert time_zone.read_host_zone(tmp_path) == "Europe/Berlin"
    assert host_zone.record_from_docker(tmp_path / "missing", "img", run=answering("UTC\n--ems-localtime--\n")) == "UTC"
    assert not (tmp_path / "missing").exists()


def test_the_admin_leaves_the_hosts_zone_in_the_ems_data_directory_as_it_starts(tmp_path):
    from admin import __main__ as admin_main

    seen = {}

    def record(data_dir, image):
        seen.update(data_dir=data_dir, image=image)
        return "Europe/Berlin"

    zone = admin_main.record_host_zone(lambda: SimpleNamespace(data_dir=tmp_path), record, lambda: "admin-image")

    assert zone == "Europe/Berlin"
    assert seen == {"data_dir": tmp_path, "image": "admin-image"}
    assert admin_main.record_host_zone(lambda: 1 / 0, record, lambda: "admin-image") is None


def test_the_admin_starts_the_reading_outside_its_test_mode():
    import ast
    from pathlib import Path

    tree = ast.parse((Path(__file__).resolve().parents[1] / "admin" / "__main__.py").read_text(encoding="utf-8"))
    main = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "main")
    started = [
        node
        for node in ast.walk(main)
        if isinstance(node, ast.Call) and any(keyword.arg == "target" and getattr(keyword.value, "id", None) == "record_host_zone" for keyword in node.keywords)
    ]

    assert len(started) == 1
    guards = [
        node
        for node in ast.walk(main)
        if isinstance(node, ast.If) and "EMS_ADMIN_TEST_MODE" in ast.unparse(node.test) and any(child is started[0] for child in ast.walk(node))
    ]
    assert guards and ast.unparse(guards[0].test).startswith("not ")


@pytest.mark.parametrize("image", ["", "--privileged", None])
def test_an_image_reference_docker_would_read_as_an_option_is_never_run(image):
    calls = []

    assert host_zone.read_host_zone_through_docker(image, run=lambda argv, **kwargs: calls.append(argv)) is None
    assert calls == []

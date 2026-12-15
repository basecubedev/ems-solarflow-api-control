# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The automatic update: its settings, its schedule, what it installs and how a run ends."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from admin import auto_update as auto_update_module
from admin.auto_update import (
    UPGRADE_OPTIONS,
    AutoUpdateService,
    AutoUpdateSettings,
    AutoUpdateStateStore,
    choose_target,
    due_slot,
    next_run,
)
from ems.config_catalog import (
    AUTO_UPDATE_CHANNELS,
    AUTO_UPDATE_FREQUENCIES,
    AUTO_UPDATE_STABLE_RELEASES,
    AUTO_UPDATE_WEEKDAYS,
    _DEFAULT_TEMPLATE,
    get_config_feature_sections,
)

pytestmark = [pytest.mark.unit, pytest.mark.admin, pytest.mark.maintenance]

BERLIN = ZoneInfo("Europe/Berlin")


def at(text, zone=BERLIN):
    return datetime.fromisoformat(text).replace(tzinfo=zone)


def settings(**values):
    return AutoUpdateSettings.from_config({"auto_update": {"enabled": True, **values}})


def test_the_template_has_it_off_on_tuesday_between_midnight_and_five_for_stable_fix_releases():
    section = _DEFAULT_TEMPLATE["auto_update"]

    read = AutoUpdateSettings.from_config({"auto_update": section})

    assert read.enabled is False
    assert (read.channel, read.stable_releases, read.days) == ("stable", "fix", ("tue",))
    assert (read.window_start, read.window_end, read.include_influxdb) == ("00:00", "05:00", False)


def test_a_config_without_the_section_reads_as_off():
    assert AutoUpdateSettings.from_config({}).enabled is False
    assert AutoUpdateSettings.from_config(None).enabled is False


def test_a_wrong_value_takes_its_default_and_only_true_switches_it_on():
    read = AutoUpdateSettings.from_config(
        {"auto_update": {"enabled": "yes", "channel": "beta", "frequency": "monthly", "day": "tuesday", "window_start": "25:00"}}
    )

    assert read.enabled is False
    assert (read.channel, read.frequency, read.day, read.window_start) == ("stable", "weekly", "tue", "00:00")


@pytest.mark.parametrize(
    ("frequency", "days"),
    [
        ("weekly", ("fri",)),
        ("daily", AUTO_UPDATE_WEEKDAYS),
        ("weekdays", ("mon", "tue", "wed", "thu", "fri")),
        ("weekend", ("sat", "sun")),
    ],
)
def test_how_often_names_the_days(frequency, days):
    assert settings(frequency=frequency, day="fri").days == days


def test_the_catalogue_section_offers_what_the_service_reads():
    section = next(item for item in get_config_feature_sections() if item["id"] == "auto_update")
    fields = {field["path"]: field for field in section["fields"]}

    assert section["enabled_path"] == "auto_update.enabled"
    assert set(fields) == {f"auto_update.{key}" for key in _DEFAULT_TEMPLATE["auto_update"] if not key.startswith("_")}
    assert tuple(fields["auto_update.channel"]["options"]) == AUTO_UPDATE_CHANNELS
    assert tuple(fields["auto_update.stable_releases"]["options"]) == AUTO_UPDATE_STABLE_RELEASES
    assert tuple(fields["auto_update.frequency"]["options"]) == AUTO_UPDATE_FREQUENCIES
    assert tuple(fields["auto_update.day"]["options"]) == AUTO_UPDATE_WEEKDAYS


def test_the_run_is_at_the_installations_minute_of_the_window():
    wednesday = at("2026-12-16T12:00")

    assert next_run(settings(), wednesday, 0.5, BERLIN) == at("2026-12-22T02:30")
    assert next_run(settings(), wednesday, 0.0, BERLIN) == at("2026-12-22T00:00")
    assert next_run(settings(), wednesday, 0.999, BERLIN) == at("2026-12-22T04:59")


def test_a_run_switched_off_has_no_next_run():
    assert next_run(AutoUpdateSettings(), at("2026-12-16T12:00"), 0.5, BERLIN) is None


def test_a_run_is_due_from_its_minute_until_the_window_closes():
    rule = settings()

    assert due_slot(rule, at("2026-12-22T02:29"), 0.5, BERLIN) is None
    assert due_slot(rule, at("2026-12-22T02:30"), 0.5, BERLIN) == (at("2026-12-22T02:30"), "2026-12-22")
    assert due_slot(rule, at("2026-12-22T04:59"), 0.5, BERLIN)[1] == "2026-12-22"
    assert due_slot(rule, at("2026-12-22T05:01"), 0.5, BERLIN) is None


def test_a_due_run_already_handled_names_the_next_one():
    assert next_run(settings(), at("2026-12-22T03:00"), 0.5, BERLIN) == at("2026-12-22T02:30")
    assert next_run(settings(), at("2026-12-22T03:00"), 0.5, BERLIN, handled="2026-12-22") == at("2026-12-29T02:30")


def test_a_window_past_midnight_belongs_to_the_day_it_starts():
    rule = settings(window_start="23:00", window_end="01:00")

    assert next_run(rule, at("2026-12-21T12:00"), 0.75, BERLIN) == at("2026-12-23T00:30")
    assert due_slot(rule, at("2026-12-23T00:45"), 0.75, BERLIN)[1] == "2026-12-22"


def test_the_same_time_twice_is_that_time_with_half_an_hour_of_grace():
    rule = settings(window_start="03:15", window_end="03:15")

    assert next_run(rule, at("2026-12-16T12:00"), 0.9, BERLIN) == at("2026-12-22T03:15")
    assert due_slot(rule, at("2026-12-22T03:44"), 0.9, BERLIN) is not None
    assert due_slot(rule, at("2026-12-22T03:46"), 0.9, BERLIN) is None


def test_a_window_the_spring_clock_change_skips_runs_at_the_hour_that_follows_it():
    rule = settings(frequency="daily", window_start="02:00", window_end="03:00")

    upcoming = next_run(rule, at("2027-03-28T00:30"), 0.5, BERLIN)

    assert upcoming == datetime(2027, 3, 28, 1, 0, tzinfo=timezone.utc)
    assert due_slot(rule, upcoming + timedelta(minutes=1), 0.5, BERLIN) == (upcoming, "2027-03-28")


def test_a_window_through_the_autumn_clock_change_draws_from_the_time_that_really_passes():
    rule = settings(frequency="daily", window_start="02:00", window_end="03:00")

    upcoming = next_run(rule, at("2027-10-31T00:30"), 0.75, BERLIN)

    assert upcoming.astimezone(timezone.utc) == datetime(2027, 10, 31, 1, 30, tzinfo=timezone.utc)
    assert due_slot(rule, upcoming, 0.75, BERLIN) is not None


def listing(**values):
    base = {
        "active_release": "v0.11.4",
        "latest_stable": "v0.11.5",
        "running_build": {"build_serial": 393},
        "releases": [
            {"tag": "v0.11.5", "channel": "stable", "selectable": True, "upgrade_state": "upgrade_available"},
            {"tag": "latest", "selectable": True, "upgrade_state": "upgrade_available", "build": {"build_serial": 400}},
        ],
    }
    base.update(values)
    return base


def test_stable_takes_a_fix_release_of_the_line_that_runs():
    assert choose_target(listing(), settings()) == ("v0.11.5", None)


def test_a_new_release_line_waits_for_the_operator_unless_every_release_is_allowed():
    offer = listing(
        latest_stable="v0.12.0",
        releases=[{"tag": "v0.12.0", "channel": "stable", "selectable": True, "upgrade_state": "upgrade_available"}],
    )

    tag, (outcome, message) = choose_target(offer, settings())

    assert tag is None and outcome == "skipped" and "new release line" in message
    assert choose_target(offer, settings(stable_releases="all")) == ("v0.12.0", None)


def test_a_fix_release_is_taken_while_a_new_line_is_out():
    offer = listing(
        active_release="v0.11.3",
        latest_stable="v0.12.0",
        releases=[
            {"tag": "v0.12.0", "channel": "stable", "selectable": True, "upgrade_state": "upgrade_available"},
            {"tag": "v0.11.5", "channel": "stable", "selectable": True, "upgrade_state": "upgrade_available"},
            {"tag": "v0.11.4", "channel": "stable", "selectable": True, "upgrade_state": "upgrade_available"},
            {"tag": "v0.11.3", "channel": "stable", "selectable": False, "active": True, "upgrade_state": "already_current"},
            {"tag": "v0.11.6-rc1", "channel": "rc", "selectable": True, "upgrade_state": "upgrade_available"},
        ],
    )

    assert choose_target(offer, settings()) == ("v0.11.5", None)


def test_no_newer_stable_release_is_up_to_date():
    assert choose_target(listing(latest_stable=None, releases=[]), settings())[1][0] == "up_to_date"
    assert choose_target(listing(latest_stable=None, releases=[]), settings(stable_releases="all"))[1][0] == "up_to_date"


def test_a_stable_release_the_listing_does_not_offer_is_skipped():
    offer = listing(releases=[{"tag": "v0.11.5", "selectable": False, "reason": "Docker setup resources are missing for this release."}])

    tag, (outcome, message) = choose_target(offer, settings())

    assert tag is None and outcome == "skipped" and message.startswith("Docker setup resources")


def test_fix_releases_only_need_a_stable_release_running():
    tag, (outcome, message) = choose_target(listing(active_release="latest"), settings())

    assert tag is None and outcome == "skipped" and "no stable release" in message


def test_latest_takes_a_newer_rolling_build_only():
    rule = settings(channel="latest")

    assert choose_target(listing(), rule) == ("latest", None)
    current = listing(releases=[{"tag": "latest", "selectable": False, "upgrade_state": "already_current", "build": {"build_serial": 393}}])
    assert choose_target(current, rule)[1][0] == "up_to_date"
    older = listing(releases=[{"tag": "latest", "selectable": True, "upgrade_state": "upgrade_available", "build": {"build_serial": 393}}])
    assert choose_target(older, rule)[1][0] == "up_to_date"


def test_latest_without_a_build_number_cannot_tell_and_is_skipped():
    unknown = listing(releases=[{"tag": "latest", "selectable": True, "upgrade_state": "upgrade_available", "build": None}])

    assert choose_target(unknown, settings(channel="latest"))[1][0] == "skipped"


def test_latest_is_not_installed_over_a_build_whose_number_is_unknown():
    assert choose_target(listing(running_build=None), settings(channel="latest"))[1][0] == "skipped"
    assert choose_target(listing(running_build={"build_serial": None}), settings(channel="latest"))[1][0] == "skipped"


def test_an_unreadable_catalogue_is_skipped():
    assert choose_target(None, settings())[1][0] == "skipped"


class Clock:
    def __init__(self, moment):
        self.moment = moment

    def __call__(self):
        return self.moment


class Host:
    """What the service reads and starts, recorded."""

    def __init__(self, config, releases):
        self.config = config
        self.releases = releases
        self.validated = []
        self.executed = []
        self.validate_answer = (200, {"valid": True, "selection_fingerprint": "fp-1"})
        self.execute_answer = (202, {"operation_id": "op-1"})
        self.transition = {"ok": True, "active": False, "transition": None}
        self.job = None
        self.influx = {"state": "current"}
        self.influx_started = []
        self.influx_answer = (202, {"ok": True, "job_id": "influx-1"})
        self.influx_job = "running"
        self.on_execute = lambda: None

    def validate(self, tag):
        self.validated.append(tag)
        return self.validate_answer

    def execute(self, body):
        self.executed.append(body)
        self.on_execute()
        status, answer = self.execute_answer
        if status == 202:
            running = {
                "operation_id": answer["operation_id"],
                "stage": "ems_operation_running",
                "mode": "guided_upgrade",
                "system_tag": body["target_release"],
            }
            self.transition = {"ok": True, "active": True, "transition": running}
        return self.execute_answer

    def influx_start(self, image):
        self.influx_started.append(image)
        return self.influx_answer


def service(tmp_path, clock, host, *, draw=lambda: 0.5):
    return AutoUpdateService(
        AutoUpdateStateStore(tmp_path / "state" / "auto-update.json"),
        read_config=lambda: host.config,
        list_releases=lambda: host.releases,
        validate=host.validate,
        execute=host.execute,
        alignment_status=lambda: host.transition,
        job_status=lambda operation_id: host.job,
        influx_plan=lambda: host.influx,
        influx_start=host.influx_start,
        influx_job_status=lambda job_id: host.influx_job,
        zone=lambda: BERLIN,
        now=clock,
        draw=draw,
    )


@pytest.fixture
def host():
    return Host({"auto_update": {"enabled": True}}, listing())


def test_switched_off_it_reads_nothing_and_starts_nothing(tmp_path, host):
    host.config = {"auto_update": {"enabled": False}}

    result = service(tmp_path, Clock(at("2026-12-22T02:40")), host).tick()

    assert result is None and host.validated == [] and host.executed == []


def test_before_its_minute_it_starts_nothing(tmp_path, host):
    assert service(tmp_path, Clock(at("2026-12-22T02:29")), host).tick() is None
    assert host.executed == []


def test_a_due_run_starts_the_guided_upgrade_with_the_update_pages_defaults(tmp_path, host):
    result = service(tmp_path, Clock(at("2026-12-22T02:31")), host).tick()

    assert result == "started"
    assert host.validated == ["v0.11.5"]
    assert host.executed == [
        {
            "confirm": True,
            "target_release": "v0.11.5",
            "options": UPGRADE_OPTIONS,
            "migration_revision": None,
            "selection_fingerprint": "fp-1",
        }
    ]
    assert UPGRADE_OPTIONS["backup"] is True


def test_the_minute_is_drawn_once_and_kept(tmp_path, host):
    draws = iter([0.25, 0.75])
    clock = Clock(at("2026-12-16T12:00"))
    first = service(tmp_path, clock, host, draw=lambda: next(draws))

    assert first.status()["next_run"] == "2026-12-22T01:15:00+01:00"
    again = service(tmp_path, clock, host, draw=lambda: next(draws))
    assert again.status()["next_run"] == "2026-12-22T01:15:00+01:00"


def test_a_started_run_is_followed_and_ends_completed_without_a_second_start(tmp_path, host):
    clock = Clock(at("2026-12-22T02:31"))
    auto = service(tmp_path, clock, host)
    auto.tick()
    clock.moment = at("2026-12-22T02:35")

    assert auto.tick() is None
    host.transition = {"ok": True, "active": False, "transition": {"operation_id": "op-1", "stage": "completed"}}
    clock.moment = at("2026-12-22T02:40")
    assert auto.tick() == "completed"
    clock.moment = at("2026-12-22T03:00")
    assert auto.tick() is None
    status = auto.status()
    assert len(host.executed) == 1
    assert status["running"] is None and status["paused"] is None
    assert status["last_run"]["outcome"] == "completed" and status["last_run"]["target"] == "v0.11.5"
    assert status["next_run"] == "2026-12-29T02:30:00+01:00"


def test_a_replaced_admin_follows_the_run_its_predecessor_started(tmp_path, host):
    clock = Clock(at("2026-12-22T02:31"))
    service(tmp_path, clock, host).tick()
    host.transition = {"ok": True, "active": False, "transition": {"operation_id": "op-1", "stage": "completed"}}

    assert service(tmp_path, clock, host).tick() == "completed"


@pytest.mark.parametrize(
    "transition",
    [
        {"operation_id": "op-1", "stage": "failed_recoverable"},
        {"operation_id": "op-1", "stage": "cancelled"},
        {"operation_id": "op-1", "stage": "ems_operation_running", "expired": True},
        {"operation_id": "op-other", "stage": "ems_operation_running"},
    ],
)
def test_a_run_that_does_not_complete_pauses_it(tmp_path, host, transition):
    clock = Clock(at("2026-12-22T02:31"))
    auto = service(tmp_path, clock, host)
    auto.tick()
    host.transition = {"ok": True, "active": True, "transition": transition}

    assert auto.tick() == "failed"
    assert auto.status()["paused"]["target"] == "v0.11.5"
    assert auto.status()["next_run"] is None


def test_a_failed_job_pauses_it(tmp_path, host):
    clock = Clock(at("2026-12-22T02:31"))
    auto = service(tmp_path, clock, host)
    auto.tick()
    host.job = "failed"

    assert auto.tick() == "failed"


def test_a_run_that_never_ends_pauses_it_after_three_hours(tmp_path, host):
    clock = Clock(at("2026-12-22T02:31"))
    auto = service(tmp_path, clock, host)
    auto.tick()
    clock.moment = at("2026-12-22T05:30")

    assert auto.tick() is None
    clock.moment = at("2026-12-22T05:32")
    assert auto.tick() == "failed"


def test_paused_it_starts_nothing_until_the_operator_resumes(tmp_path, host):
    clock = Clock(at("2026-12-22T02:31"))
    auto = service(tmp_path, clock, host)
    host.execute_answer = (500, {"ok": False, "status": "error", "message": "Upgrade failed unexpectedly."})
    assert auto.tick() == "failed"
    host.execute_answer = (202, {"operation_id": "op-2"})
    clock.moment = at("2026-12-29T02:31")

    assert auto.tick() is None
    assert auto.resume() is True
    assert auto.resume() is False
    assert auto.tick() == "started"
    assert len(host.executed) == 2


@pytest.mark.parametrize(
    "answer",
    [
        (409, {"ok": False, "status": "conflict", "reason": "mqtt_migration_review_stale", "message": "Review it."}),
        (409, {"ok": False, "error": "setup_abandon_required", "message": "An unfinished Guided Setup is still active."}),
        (409, {"ok": False, "status": "conflict", "reason": "upgrade_direction_blocked"}),
    ],
)
def test_a_run_that_needs_the_operator_is_skipped_and_tried_again_next_time(tmp_path, host, answer):
    clock = Clock(at("2026-12-22T02:31"))
    auto = service(tmp_path, clock, host)
    host.execute_answer = answer

    assert auto.tick() == "skipped"
    status = auto.status()
    assert status["paused"] is None and "needs a decision" in status["last_run"]["message"]
    assert status["next_run"] == "2026-12-29T02:30:00+01:00"


@pytest.mark.parametrize(
    "answer",
    [
        (409, {"ok": False, "error": "system_transition_in_progress"}),
        (409, {"ok": False, "error": "influx_upgrade_running"}),
    ],
)
def test_a_run_meeting_another_job_is_skipped(tmp_path, host, answer):
    host.execute_answer = answer

    assert service(tmp_path, Clock(at("2026-12-22T02:31")), host).tick() == "skipped"


@pytest.mark.parametrize(
    "transition",
    [
        {"ok": True, "active": True, "transition": {"operation_id": "op-0", "stage": "failed_recoverable"}},
        {"ok": False, "active": True, "error": "system_alignment_status_failed", "transition": None},
    ],
)
def test_a_transition_in_progress_or_unreadable_skips_the_run_before_anything_is_read(tmp_path, host, transition):
    host.transition = transition
    auto = service(tmp_path, Clock(at("2026-12-22T02:31")), host)

    assert auto.tick() == "skipped"
    assert host.validated == [] and host.executed == []
    assert auto.status()["paused"] is None


def test_a_target_that_does_not_verify_is_skipped_without_starting(tmp_path, host):
    host.validate_answer = (409, {"ok": False, "error": "image_unavailable", "message": "The image could not be read."})

    assert service(tmp_path, Clock(at("2026-12-22T02:31")), host).tick() == "skipped"
    assert host.executed == []


def test_nothing_newer_is_recorded_as_up_to_date(tmp_path, host):
    host.releases = listing(latest_stable=None, releases=[])
    auto = service(tmp_path, Clock(at("2026-12-22T02:31")), host)

    assert auto.tick() == "up_to_date"
    assert auto.status()["last_run"]["outcome"] == "up_to_date"
    assert host.validated == []


def test_with_influxdb_a_completed_run_is_followed_by_the_influxdb_upgrade(tmp_path, host):
    host.config = {"auto_update": {"enabled": True, "include_influxdb": True}}
    host.influx = {"state": "available", "target_image": "influxdb:2.10.3"}
    clock = Clock(at("2026-12-22T02:31"))
    auto = service(tmp_path, clock, host)
    auto.tick()
    host.transition = {"ok": True, "active": False, "transition": {"operation_id": "op-1", "stage": "completed"}}

    assert auto.tick() == "started"
    assert host.influx_started == ["influxdb:2.10.3"]
    assert auto.tick() is None
    host.influx_job = "succeeded"
    assert auto.tick() == "completed"
    assert "InfluxDB" in auto.status()["last_run"]["message"]


def test_a_failed_influxdb_upgrade_pauses_it(tmp_path, host):
    host.config = {"auto_update": {"enabled": True, "include_influxdb": True}}
    host.influx = {"state": "available", "target_image": "influxdb:2.10.3"}
    clock = Clock(at("2026-12-22T02:31"))
    auto = service(tmp_path, clock, host)
    auto.tick()
    host.transition = {"ok": True, "active": False, "transition": {"operation_id": "op-1", "stage": "completed"}}
    auto.tick()
    host.influx_job = "failed"

    assert auto.tick() == "failed"
    assert auto.status()["paused"] is not None


def test_without_influxdb_the_influxdb_upgrade_is_left_alone(tmp_path, host):
    host.influx = {"state": "available", "target_image": "influxdb:2.10.3"}
    clock = Clock(at("2026-12-22T02:31"))
    auto = service(tmp_path, clock, host)
    auto.tick()
    host.transition = {"ok": True, "active": False, "transition": {"operation_id": "op-1", "stage": "completed"}}

    assert auto.tick() == "completed"
    assert host.influx_started == []


def test_an_influxdb_needing_no_upgrade_completes_the_run(tmp_path, host):
    host.config = {"auto_update": {"enabled": True, "include_influxdb": True}}
    clock = Clock(at("2026-12-22T02:31"))
    auto = service(tmp_path, clock, host)
    auto.tick()
    host.transition = {"ok": True, "active": False, "transition": {"operation_id": "op-1", "stage": "completed"}}

    assert auto.tick() == "completed"
    assert host.influx_started == []


def test_a_broken_read_never_raises_out_of_a_tick(tmp_path, host):
    def broken():
        raise RuntimeError("catalogue unreachable")

    auto = service(tmp_path, Clock(at("2026-12-22T02:31")), host)
    auto._list_releases = broken

    assert auto.tick() == "skipped"
    following = service(tmp_path / "other", Clock(at("2026-12-22T02:31")), host)
    assert following.tick() == "started"
    following._alignment_status = broken
    assert following.tick() is None
    assert following.status()["running"]["operation_id"] == "op-1"


def test_the_record_survives_a_corrupt_file(tmp_path):
    path = tmp_path / "auto-update.json"
    path.write_text("{not json", encoding="utf-8")

    state = AutoUpdateStateStore(path).read()

    assert state["slot_fraction"] is None and state["paused"] is None and state["running"] is None


def test_utc_and_local_moments_agree(tmp_path, host):
    utc = at("2026-12-22T02:31").astimezone(timezone.utc)

    assert service(tmp_path, Clock(utc), host).tick() == "started"


def test_a_follow_that_keeps_failing_pauses_it_once_overdue(tmp_path, host):
    clock = Clock(at("2026-12-22T02:31"))
    auto = service(tmp_path, clock, host)
    auto.tick()

    def broken():
        raise RuntimeError("status store unreadable")

    auto._alignment_status = broken
    assert auto.tick() is None
    clock.moment = at("2026-12-22T05:32")
    assert auto.tick() == "failed"
    assert "could not be followed" in auto.status()["paused"]["message"]


def starting_record(tmp_path, started_at, previous=None):
    store = AutoUpdateStateStore(tmp_path / "state" / "auto-update.json")
    record = {
        "phase": "system",
        "operation_id": None,
        "target": "v0.11.5",
        "slot": "2026-12-22",
        "started_at": started_at,
        "include_influxdb": False,
        "previous_operation_id": previous,
    }
    store.update(lambda data: data.update(running=record, handled_slot="2026-12-22", slot_fraction=0.5))


def guided(operation_id, *, tag="v0.11.5", created_at="2026-12-22T01:32:00+00:00", stage="completed"):
    transition = {"operation_id": operation_id, "stage": stage, "mode": "guided_upgrade", "system_tag": tag, "created_at": created_at}
    return {"ok": True, "active": stage != "completed", "transition": transition}


def test_the_run_is_recorded_before_the_upgrade_is_asked_to_start(tmp_path, host):
    auto = service(tmp_path, Clock(at("2026-12-22T02:31")), host)
    seen = []
    host.on_execute = lambda: seen.append(auto.store.read()["running"])

    auto.tick()

    assert seen[0]["operation_id"] is None and seen[0]["target"] == "v0.11.5"
    assert seen[0]["previous_operation_id"] is None


def test_the_run_remembers_the_operation_that_was_there_before_it(tmp_path, host):
    host.transition = guided("op-old", created_at="2026-12-15T01:31:00+00:00")
    host.transition["active"] = False
    auto = service(tmp_path, Clock(at("2026-12-22T02:31")), host)
    seen = []
    host.on_execute = lambda: seen.append(auto.store.read()["running"])

    auto.tick()

    assert seen[0]["previous_operation_id"] == "op-old"


def test_an_admin_stopped_before_it_recorded_the_operation_takes_the_upgrade_it_began(tmp_path, host):
    starting_record(tmp_path, "2026-12-22T01:31:00+00:00", previous="op-old")
    host.transition = guided("op-9")

    auto = service(tmp_path, Clock(at("2026-12-22T02:40")), host)

    assert auto.tick() == "completed"
    assert auto.status()["last_run"]["target"] == "v0.11.5"
    assert host.executed == []


@pytest.mark.parametrize(
    "transition",
    [
        guided("op-old", created_at="2026-12-22T01:32:00+00:00"),
        guided("op-week", created_at="2026-12-15T01:31:00+00:00"),
        guided("op-week", created_at="2026-12-15T01:31:00+00:00", stage="failed_recoverable"),
        guided("op-9", tag="v0.11.4"),
        {"ok": True, "active": False, "transition": None},
    ],
    ids=["the-operation-before-it", "created-before-it", "an-older-failure", "another-release", "none"],
)
def test_a_start_that_began_nothing_is_recorded_as_interrupted_after_a_quarter_of_an_hour(tmp_path, host, transition):
    starting_record(tmp_path, "2026-12-22T01:31:00+00:00", previous="op-old")
    host.transition = transition
    clock = Clock(at("2026-12-22T02:40"))
    auto = service(tmp_path, clock, host)

    assert auto.tick() is None
    clock.moment = at("2026-12-22T02:47")
    assert auto.tick() == "skipped"
    status = auto.status()
    assert "interrupted" in status["last_run"]["message"] and status["paused"] is None and status["running"] is None


def test_a_run_whose_record_another_operation_replaced_ends_as_its_job_ended(tmp_path, host):
    clock = Clock(at("2026-12-22T02:31"))
    auto = service(tmp_path, clock, host)
    auto.tick()
    host.transition = {"ok": True, "active": True, "transition": {"operation_id": "op-other", "stage": "admin_update_pending"}}
    host.job = "succeeded"

    assert auto.tick() == "completed"


def influx_run(tmp_path, host):
    host.config = {"auto_update": {"enabled": True, "include_influxdb": True}}
    host.influx = {"state": "available", "target_image": "influxdb:2.10.3"}
    clock = Clock(at("2026-12-22T02:31"))
    auto = service(tmp_path, clock, host)
    auto.tick()
    host.transition = {"ok": True, "active": False, "transition": {"operation_id": "op-1", "stage": "completed"}}
    assert auto.tick() == "started"
    return auto, clock


@pytest.mark.parametrize(("record", "outcome"), [({"state": "upgraded", "to_image": "influxdb:2.10.3"}, "completed"), ({"state": "failed", "to_image": "influxdb:2.10.3"}, "failed")])
def test_an_influxdb_job_an_admin_restart_forgot_ends_as_its_record_says(tmp_path, host, record, outcome):
    auto, _clock = influx_run(tmp_path, host)
    host.influx_job = None
    host.influx = {"state": "current", "last": record}

    assert auto.tick() == outcome


def test_an_influxdb_job_that_never_ends_pauses_it(tmp_path, host):
    auto, clock = influx_run(tmp_path, host)
    clock.moment = at("2026-12-22T05:40")

    assert auto.tick() == "failed"


@pytest.mark.parametrize(
    ("plan", "words"),
    [
        ({"state": "current"}, "InfluxDB needs no upgrade"),
        ({"state": "low_memory", "message": "Too little free memory."}, "InfluxDB was not upgraded: Too little free memory."),
        ({"state": "blocked"}, "InfluxDB was not upgraded: its state is blocked"),
    ],
)
def test_an_influxdb_that_is_not_offered_an_upgrade_says_why(tmp_path, host, plan, words):
    host.config = {"auto_update": {"enabled": True, "include_influxdb": True}}
    host.influx = plan
    clock = Clock(at("2026-12-22T02:31"))
    auto = service(tmp_path, clock, host)
    auto.tick()
    host.transition = {"ok": True, "active": False, "transition": {"operation_id": "op-1", "stage": "completed"}}

    assert auto.tick() == "completed"
    assert auto.status()["last_run"]["message"].endswith(words) or words in auto.status()["last_run"]["message"]
    assert host.influx_started == []


def test_a_run_handled_already_leaves_an_overlapping_window_to_start(tmp_path, host, monkeypatch):
    first = (at("2026-12-21T02:00"), at("2026-12-22T03:00"), "2026-12-21")
    second = (at("2026-12-22T02:30"), at("2026-12-22T05:00"), "2026-12-22")
    monkeypatch.setattr(auto_update_module, "slots_around", lambda *_args: [first, second])
    auto = service(tmp_path, Clock(at("2026-12-22T02:40")), host)
    auto.store.update(lambda data: data.update(handled_slot="2026-12-21"))

    assert auto.tick() == "started"
    assert auto.store.read()["handled_slot"] == "2026-12-22"


def test_a_newer_rolling_build_the_page_does_not_offer_names_its_reason():
    blocked = listing(releases=[{"tag": "latest", "selectable": False, "reason": "Docker setup resources could not be verified.", "upgrade_state": None, "build": {"build_serial": 400}}])

    tag, (outcome, message) = choose_target(blocked, settings(channel="latest"))

    assert tag is None and outcome == "skipped"
    assert message == "Rolling build 400 cannot be installed now: Docker setup resources could not be verified."


def test_a_rolling_build_number_the_listing_lacks_is_said_so():
    generic = "Rolling Docker channel, not a stable release"
    unknown = listing(running_build=None, releases=[{"tag": "latest", "selectable": True, "reason": generic, "upgrade_state": "upgrade_available", "build": {"build_serial": 400}}])

    message = choose_target(unknown, settings(channel="latest"))[1][1]

    assert "build number" in message and generic not in message


@pytest.mark.parametrize(
    "created_at",
    ["2026-12-22T01:31:00Z", "not a time", None],
    ids=["the-same-second-as-the-record", "unreadable", "missing"],
)
def test_the_upgrade_a_start_began_is_taken_whatever_its_creation_time_says(tmp_path, host, created_at):
    starting_record(tmp_path, "2026-12-22T01:31:00+00:00", previous="op-old")
    host.transition = guided("op-9", created_at=created_at)

    assert service(tmp_path, Clock(at("2026-12-22T02:40")), host).tick() == "completed"


def test_a_rolling_build_the_page_offers_but_cannot_judge_keeps_the_generic_reason_out():
    generic = "Rolling Docker channel, not a stable release"
    undecided = listing(releases=[{"tag": "latest", "selectable": True, "reason": generic, "upgrade_state": "identity_unknown", "build": {"build_serial": 400}}])

    assert choose_target(undecided, settings(channel="latest"))[1] == ("skipped", "Rolling build 400 cannot be installed now.")

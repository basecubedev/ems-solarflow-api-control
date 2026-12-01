# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
import unittest

import pytest

from ems.config import normalize_influxdb_config
from ems.history import schema

pytestmark = [
    pytest.mark.integration,
]


class FakeInfluxClient:
    """In-memory stand-in for HistoryInfluxClient used to test schema sync."""

    def __init__(self):
        self.buckets = {}  # name -> retention_seconds
        self.tasks = {}  # id -> {id, name, flux, status, lastRunStatus, ...}
        self._task_seq = 0
        self.calls = []
        self.old_points = set()  # buckets holding points older than any retention asked about
        self.latest = {}  # bucket -> newest point time in the asked window

    def get_org_id(self):
        return "org-1"

    # buckets
    def find_bucket(self, name):
        if name not in self.buckets:
            return None
        return {"id": f"b-{name}", "name": name, "_retention": self.buckets[name]}

    def bucket_retention_seconds(self, bucket):
        return int(bucket.get("_retention", 0) or 0)

    def ensure_bucket_retention(self, name, retention_seconds):
        retention_seconds = int(retention_seconds or 0)
        if name not in self.buckets:
            self.buckets[name] = retention_seconds
            self.calls.append(("create_bucket", name, retention_seconds))
            return self.find_bucket(name), "created"
        if self.buckets[name] == retention_seconds:
            return self.find_bucket(name), "unchanged"
        self.buckets[name] = retention_seconds
        self.calls.append(("update_bucket", name, retention_seconds))
        return self.find_bucket(name), "updated"

    def ensure_bucket(self, name, retention_seconds=0):
        if name in self.buckets:
            return self.find_bucket(name), False
        self.buckets[name] = int(retention_seconds or 0)
        self.calls.append(("create_bucket", name, self.buckets[name]))
        return self.find_bucket(name), True

    def update_bucket_retention(self, bucket_id, retention_seconds):
        name = bucket_id[len("b-"):]
        self.buckets[name] = int(retention_seconds or 0)
        self.calls.append(("update_bucket", name, self.buckets[name]))
        return self.find_bucket(name)

    def latest_point_time(self, name, seconds_back):
        self.calls.append(("latest_point_time", name, seconds_back))
        return self.latest.get(name)

    def has_points_before(self, name, seconds_ago):
        self.calls.append(("has_points_before", name, seconds_ago))
        return name in self.old_points

    # tasks
    def list_tasks(self, limit=500):
        return list(self.tasks.values())

    def create_task(self, flux, status="active", org_id=None):
        self._task_seq += 1
        task_id = f"t-{self._task_seq}"
        name = _task_name_from_flux(flux)
        self.tasks[task_id] = {
            "id": task_id,
            "name": name,
            "flux": flux,
            "status": status,
            "lastRunStatus": "success",
        }
        self.calls.append(("create_task", name))
        return self.tasks[task_id]

    def update_task(self, task_id, flux=None, status=None):
        task = self.tasks[task_id]
        if flux is not None:
            task["flux"] = flux
        if status is not None:
            task["status"] = status
        self.calls.append(("update_task", task["name"], status))
        return task

    def delete_task(self, task_id):
        task = self.tasks.pop(task_id)
        self.calls.append(("delete_task", task["name"]))


def _task_name_from_flux(flux):
    # extract name: "..." from option task = {name: "...", every: ...}
    marker = 'name: "'
    start = flux.index(marker) + len(marker)
    end = flux.index('"', start)
    return flux[start:end]


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.config = normalize_influxdb_config(
            {"enabled": True, "bucket_prefix": "ems"}
        )

    def test_first_sync_creates_buckets_and_tasks(self):
        client = FakeInfluxClient()
        report = schema.sync(client, self.config)

        # raw + 1m + 5m + 1h, the forecast's 30m and its own bucket
        self.assertEqual(
            sorted(b["name"] for b in report["buckets"]),
            ["ems_1h", "ems_1m", "ems_30m", "ems_5m", "ems_forecast", "ems_raw"],
        )
        self.assertTrue(all(b["action"] == "created" for b in report["buckets"]))

        self.assertEqual(
            sorted(t["name"] for t in report["tasks"]),
            [
                "ems-downsample-1h", "ems-downsample-1h:battery", "ems-downsample-1h:cells",
                "ems-downsample-1m", "ems-downsample-1m:battery", "ems-downsample-1m:cells",
                "ems-downsample-30m",
                "ems-downsample-5m", "ems-downsample-5m:battery", "ems-downsample-5m:cells",
            ],
        )
        self.assertTrue(all(t["action"] == "created" for t in report["tasks"]))

    def test_retention_applied_from_config(self):
        client = FakeInfluxClient()
        schema.sync(client, self.config)
        # raw_days default 14
        self.assertEqual(client.buckets["ems_raw"], 14 * 86400)
        self.assertEqual(client.buckets["ems_1h"], 1825 * 86400)

    def test_second_sync_is_idempotent(self):
        client = FakeInfluxClient()
        schema.sync(client, self.config)
        client.calls.clear()

        report = schema.sync(client, self.config)
        self.assertEqual(client.calls, [])
        self.assertTrue(all(b["action"] == "unchanged" for b in report["buckets"]))
        self.assertTrue(all(t["action"] == "unchanged" for t in report["tasks"]))

    def test_retention_change_updates_bucket(self):
        client = FakeInfluxClient()
        schema.sync(client, self.config)

        changed = normalize_influxdb_config(
            {
                "enabled": True,
                "bucket_prefix": "ems",
                "retention": {"raw_days": 30},
            }
        )
        report = schema.sync(client, changed)
        raw = next(b for b in report["buckets"] if b["name"] == "ems_raw")
        self.assertEqual(raw["action"], "updated")
        self.assertEqual(client.buckets["ems_raw"], 30 * 86400)

    def test_obsolete_task_is_disabled(self):
        client = FakeInfluxClient()
        schema.sync(client, self.config)

        # Drop the 5m->1h downsampling step from config.
        reduced = normalize_influxdb_config(
            {
                "enabled": True,
                "bucket_prefix": "ems",
                "downsampling": [
                    {"source": "raw", "target": "1m", "window": "1m"},
                    {"source": "1m", "target": "5m", "window": "5m"},
                ],
            }
        )
        report = schema.sync(client, reduced)
        disabled = [t["name"] for t in report["disabled_tasks"] if t["action"] == "disabled"]
        self.assertIn("ems-downsample-1h", disabled)
        # the disabled task is now inactive
        task = next(t for t in client.tasks.values() if t["name"] == "ems-downsample-1h")
        self.assertEqual(task["status"], "inactive")

    def test_a_duplicated_task_is_disabled_down_to_one(self):
        """InfluxDB does not make task names unique, so a race can leave two.

        Two syncs overlapping -- an Admin sync killed by its ceiling and the
        retry its own message asks for -- can both find the task missing and
        both create it. A name-keyed lookup then sees only one of the two, so
        the other would keep writing the same window for the life of the
        installation without ever appearing in a report.
        """

        client = FakeInfluxClient()
        schema.sync(client, self.config)
        original = next(
            t for t in client.tasks.values() if t["name"] == "ems-downsample-1m"
        )
        client.tasks["t-99"] = dict(original, id="t-99")

        report = schema.sync(client, self.config)

        active = [
            t
            for t in client.tasks.values()
            if t["name"] == "ems-downsample-1m" and t["status"] == "active"
        ]
        self.assertEqual([t["id"] for t in active], [original["id"]])
        self.assertIn(
            {
                "name": "ems-downsample-1m",
                "action": "disabled",
                "reason": "duplicate",
            },
            report["disabled_tasks"],
        )

    def test_a_disabled_duplicate_says_why_it_was_disabled(self):
        """Its name is also in ``tasks``, saying `unchanged` on the same pass.

        Without the reason the two lines report one name saying opposite
        things, and from the second sync onwards they are identical.
        """

        client = FakeInfluxClient()
        schema.sync(client, self.config)
        original = next(
            t for t in client.tasks.values() if t["name"] == "ems-downsample-1m"
        )
        client.tasks["t-99"] = dict(original, id="t-99")

        schema.sync(client, self.config)
        report = schema.sync(client, self.config)

        self.assertEqual(
            report["disabled_tasks"],
            [{
                "name": "ems-downsample-1m",
                "action": "unchanged",
                "reason": "duplicate",
            }],
        )
        self.assertIn(
            {"name": "ems-downsample-1m", "action": "unchanged"},
            report["tasks"],
        )

    def test_the_survivor_is_chosen_by_rank_and_not_by_the_order_listed(self):
        """Two syncs must not disable each other's winner.

        Reading the API order would flip which copy is active on every pass,
        and each flip costs the newly activated task a catch-up run.
        """

        client = FakeInfluxClient()
        schema.sync(client, self.config)
        original = next(
            t for t in client.tasks.values() if t["name"] == "ems-downsample-1m"
        )
        # Listed ahead of the original, so a sweep that trusted the listing
        # order would keep a copy instead.
        client.tasks = {
            "t-98": dict(original, id="t-98"),
            "t-99": dict(original, id="t-99"),
            **client.tasks,
        }

        schema.sync(client, self.config)
        schema.sync(client, self.config)

        active = [
            t
            for t in client.tasks.values()
            if t["name"] == "ems-downsample-1m" and t["status"] == "active"
        ]
        self.assertEqual([t["id"] for t in active], [original["id"]])

    def test_an_active_task_outranks_a_disabled_copy_of_its_name(self):
        """Activating the stale copy is not free.

        InfluxDB resumes an activated task from its last completion, so keeping
        the one that slept makes it backfill the whole gap while the copy that
        was actually running gets switched off.
        """

        client = FakeInfluxClient()
        schema.sync(client, self.config)
        stale = next(
            t for t in client.tasks.values() if t["name"] == "ems-downsample-1m"
        )
        stale["status"] = "inactive"
        client.tasks["t-99"] = dict(stale, id="t-99", status="active")

        schema.sync(client, self.config)

        active = [
            t["id"]
            for t in client.tasks.values()
            if t["name"] == "ems-downsample-1m" and t["status"] == "active"
        ]
        self.assertEqual(active, ["t-99"])

    def test_an_obsolete_task_that_exists_twice_is_disabled_twice(self):
        """The sweep must not stop at the first copy of a name it is retiring.

        A step dropped from the config that the same race duplicated would
        otherwise keep one task writing into a bucket nobody expects any more.
        """

        client = FakeInfluxClient()
        schema.sync(client, self.config)
        obsolete = next(
            t for t in client.tasks.values() if t["name"] == "ems-downsample-1h"
        )
        client.tasks["t-99"] = dict(obsolete, id="t-99")

        reduced = normalize_influxdb_config(
            {
                "enabled": True,
                "bucket_prefix": "ems",
                "downsampling": [
                    {"source": "raw", "target": "1m", "window": "1m"},
                    {"source": "1m", "target": "5m", "window": "5m"},
                ],
            }
        )
        report = schema.sync(client, reduced)

        still_active = [
            t["id"]
            for t in client.tasks.values()
            if t["name"] == "ems-downsample-1h" and t["status"] == "active"
        ]
        self.assertEqual(still_active, [])
        self.assertEqual(
            [t["reason"] for t in report["disabled_tasks"] if t["name"] == "ems-downsample-1h"],
            ["not_configured", "not_configured"],
        )

    def test_a_config_change_still_reaches_the_surviving_duplicate(self):
        """The realistic sequence is a killed sync first, a config edit after.

        If the duplicate made the sweep skip the update, the operator would see
        a clean report while the new window never reached InfluxDB.
        """

        client = FakeInfluxClient()
        schema.sync(client, self.config)
        original = next(
            t for t in client.tasks.values() if t["name"] == "ems-downsample-5m"
        )
        client.tasks["t-99"] = dict(original, id="t-99")

        widened = normalize_influxdb_config(
            {
                "enabled": True,
                "bucket_prefix": "ems",
                "downsampling": [
                    {"source": "raw", "target": "1m", "window": "1m"},
                    {"source": "1m", "target": "5m", "window": "10m"},
                    {"source": "5m", "target": "1h", "window": "1h"},
                ],
            }
        )
        report = schema.sync(client, widened)

        self.assertIn(
            {"name": "ems-downsample-5m", "action": "updated"}, report["tasks"]
        )
        self.assertIn("10m", client.tasks[original["id"]]["flux"])

    def test_a_task_without_an_id_never_becomes_the_survivor(self):
        """It is the one thing that cannot receive the write it would be sent.

        Ranking it first would leave the addressable copy disabled and the
        unusable one as the only active task, on every later sync as well.
        """

        client = FakeInfluxClient()
        schema.sync(client, self.config)
        original = next(
            t for t in client.tasks.values() if t["name"] == "ems-downsample-1m"
        )
        client.tasks["ghost"] = dict(original, id="")

        schema.sync(client, self.config)

        # The unusable one cannot be switched off either, so it stays; what
        # matters is that it did not cost the addressable task its place.
        self.assertEqual(client.tasks[original["id"]]["status"], "active")

    def test_a_task_without_an_id_is_left_alone_rather_than_written_to(self):
        """Disabling it means a PATCH to a task route that does not exist.

        The 404 would fail the whole sync, so the buckets would be reconciled
        and the tasks would not.
        """

        client = FakeInfluxClient()
        schema.sync(client, self.config)
        original = next(
            t for t in client.tasks.values() if t["name"] == "ems-downsample-1m"
        )
        client.tasks["ghost"] = dict(original, id=None)

        report = schema.sync(client, self.config)

        self.assertEqual(report["disabled_tasks"], [])
        self.assertNotIn(None, [call[1] for call in client.calls if call[0] == "update_task"])

    def test_a_name_with_no_addressable_task_is_treated_as_missing(self):
        """Reconciling the unusable one means a write it cannot receive.

        Creating a task that can be addressed is the only move left; the
        unusable one cannot even be switched off, so it stays where it is.
        """

        client = FakeInfluxClient()
        client.tasks["ghost"] = {
            "id": "",
            "name": "ems-downsample-1m",
            "flux": "stale",
            "status": "active",
        }

        report = schema.sync(client, self.config)

        addressable = [
            t
            for t in client.tasks.values()
            if t["name"] == "ems-downsample-1m" and t["id"]
        ]
        self.assertEqual(len(addressable), 1)
        self.assertIn({"name": "ems-downsample-1m", "action": "created"}, report["tasks"])

    def test_a_target_named_twice_in_the_config_makes_one_task(self):
        """Two entries want one task name, and the second must not add a twin.

        Creating both would leave the sync disabling on its next pass something
        it had just created itself.
        """

        client = FakeInfluxClient()
        doubled = normalize_influxdb_config(
            {
                "enabled": True,
                "bucket_prefix": "ems",
                "downsampling": [
                    {"source": "raw", "target": "1m", "window": "1m"},
                    {"source": "raw", "target": "1m", "window": "5m"},
                ],
            }
        )

        report = schema.sync(client, doubled)

        named_1m = [t for t in client.tasks.values() if t["name"] == "ems-downsample-1m"]
        self.assertEqual(len(named_1m), 1)
        self.assertEqual(
            [t["action"] for t in report["tasks"] if t["name"] == "ems-downsample-1m"], ["created", "updated"]
        )

    def test_a_config_caused_duplicate_is_not_reported_as_a_race(self):
        """The doc defines `duplicate` as two syncs running at once.

        Saying that about a twin the config itself asks for sends the operator
        looking for a race instead of at the two entries naming one target.
        """

        client = FakeInfluxClient()
        schema.sync(client, self.config)
        original = next(
            t for t in client.tasks.values() if t["name"] == "ems-downsample-1m"
        )
        client.tasks["t-99"] = dict(original, id="t-99")

        doubled = normalize_influxdb_config(
            {
                "enabled": True,
                "bucket_prefix": "ems",
                "downsampling": [
                    {"source": "raw", "target": "1m", "window": "1m"},
                    {"source": "raw", "target": "1m", "window": "5m"},
                    {"source": "1m", "target": "5m", "window": "5m"},
                    {"source": "5m", "target": "1h", "window": "1h"},
                ],
            }
        )
        report = schema.sync(client, doubled)

        self.assertEqual(
            [t["reason"] for t in report["disabled_tasks"]], ["duplicate_target"]
        )

    def test_a_clean_install_reports_no_disabled_tasks(self):
        """The duplicate sweep walks every owned task; it must stay silent when
        each name has exactly one."""

        client = FakeInfluxClient()
        schema.sync(client, self.config)

        report = schema.sync(client, self.config)

        self.assertEqual(report["disabled_tasks"], [])

    def test_reenabling_disabled_task_reactivates(self):
        client = FakeInfluxClient()
        schema.sync(client, self.config)
        # disable 1h
        reduced = normalize_influxdb_config(
            {
                "enabled": True,
                "bucket_prefix": "ems",
                "downsampling": [
                    {"source": "raw", "target": "1m", "window": "1m"},
                    {"source": "1m", "target": "5m", "window": "5m"},
                ],
            }
        )
        schema.sync(client, reduced)
        # restore full config
        report = schema.sync(client, self.config)
        task = next(t for t in report["tasks"] if t["name"] == "ems-downsample-1h")
        self.assertEqual(task["action"], "updated")
        live = next(t for t in client.tasks.values() if t["name"] == "ems-downsample-1h")
        self.assertEqual(live["status"], "active")

    def test_prefix_changes_bucket_and_task_names(self):
        client = FakeInfluxClient()
        config = normalize_influxdb_config(
            {"enabled": True, "bucket_prefix": "home2"}
        )
        report = schema.sync(client, config)
        self.assertIn("home2_raw", [b["name"] for b in report["buckets"]])
        self.assertIn("home2-downsample-1m", [t["name"] for t in report["tasks"]])


class SafeSyncTest(unittest.TestCase):
    """The sync that runs unattended creates what is missing and deletes nothing."""

    def setUp(self):
        self.config = normalize_influxdb_config({"enabled": True, "bucket_prefix": "ems"})

    def _fresh_install(self):
        client = FakeInfluxClient()
        client.buckets["ems_raw"] = 0
        return client

    def test_it_creates_the_missing_buckets_and_tasks(self):
        client = self._fresh_install()
        report = schema.sync(client, self.config, safe=True)

        self.assertEqual(sorted(client.buckets), ["ems_1h", "ems_1m", "ems_30m", "ems_5m", "ems_forecast", "ems_raw"])
        self.assertEqual(len(client.tasks), 10)
        self.assertEqual(
            [b["action"] for b in report["buckets"]], ["updated", "created", "created", "created", "created", "created"]
        )

    def test_a_raw_bucket_kept_forever_is_shortened_only_while_that_deletes_nothing(self):
        client = self._fresh_install()
        schema.sync(client, self.config, safe=True)

        self.assertEqual(client.buckets["ems_raw"], 14 * 86400)
        self.assertIn(("has_points_before", "ems_raw", 14 * 86400), client.calls)

    def test_a_retention_that_would_delete_data_is_kept_and_reported(self):
        """An appliance that never had its schema synced keeps months of raw
        telemetry in a bucket that never expires; nothing else holds that
        history, because the downsampling tasks only aggregate forward."""

        client = self._fresh_install()
        client.old_points.add("ems_raw")
        report = schema.sync(client, self.config, safe=True)

        self.assertEqual(client.buckets["ems_raw"], 0)
        raw = report["buckets"][0]
        self.assertEqual(raw["action"], "kept")
        self.assertEqual(raw["reason"], "older_data")
        self.assertEqual(raw["live_retention_seconds"], 0)
        self.assertEqual(raw["retention_seconds"], 14 * 86400)

    def test_a_probe_that_fails_keeps_the_retention(self):
        client = self._fresh_install()

        def failing(name, seconds_ago):
            raise ConnectionError("query timed out")

        client.has_points_before = failing
        report = schema.sync(client, self.config, safe=True)

        self.assertEqual(client.buckets["ems_raw"], 0)
        self.assertEqual(report["buckets"][0]["action"], "kept")
        self.assertEqual(report["buckets"][0]["reason"], "probe_failed")

    def test_a_shorter_retention_the_operator_confirmed_is_applied_over_older_data(self):
        client = self._fresh_install()
        client.old_points.add("ems_raw")

        report = schema.sync(
            client, self.config, safe=True, confirmed={"ems_raw": 14 * 86400}
        )

        self.assertEqual(client.buckets["ems_raw"], 14 * 86400)
        self.assertNotIn("has_points_before", [call[0] for call in client.calls])
        raw = report["buckets"][0]
        self.assertEqual(raw["action"], "updated")
        self.assertTrue(raw["confirmed"])

    def test_a_confirmation_counts_only_for_the_retention_it_names(self):
        client = self._fresh_install()
        client.old_points.add("ems_raw")

        report = schema.sync(
            client, self.config, safe=True, confirmed={"ems_raw": 7 * 86400}
        )

        self.assertEqual(client.buckets["ems_raw"], 0)
        self.assertEqual(report["buckets"][0]["action"], "kept")
        self.assertNotIn("confirmed", report["buckets"][0])

    def test_a_bucket_known_to_hold_older_data_still_takes_a_confirmed_retention(self):
        client = self._fresh_install()
        client.old_points.add("ems_raw")

        schema.sync(
            client,
            self.config,
            safe=True,
            known_kept=frozenset({"ems_raw"}),
            confirmed={"ems_raw": 14 * 86400},
        )

        self.assertEqual(client.buckets["ems_raw"], 14 * 86400)

    def test_a_confirmed_retention_influxdb_refuses_is_kept_and_the_rest_goes_on(self):
        client = self._fresh_install()
        client.old_points.add("ems_raw")

        def refusing(bucket_id, retention_seconds):
            error = OSError("422 Unprocessable Entity")
            error.response = type("Response", (), {"status_code": 422})()
            raise error

        client.update_bucket_retention = refusing
        report = schema.sync(client, self.config, safe=True, confirmed={"ems_raw": 14 * 86400})

        raw = report["buckets"][0]
        self.assertEqual((raw["action"], raw["reason"]), ("kept", "refused"))
        self.assertIn("422", raw["error"])
        self.assertEqual(sorted(client.buckets), ["ems_1h", "ems_1m", "ems_30m", "ems_5m", "ems_forecast", "ems_raw"])
        self.assertEqual(len(client.tasks), 10)

    def test_a_confirmed_retention_that_fails_otherwise_fails_the_sync(self):
        client = self._fresh_install()

        def unavailable(bucket_id, retention_seconds):
            error = OSError("503 Service Unavailable")
            error.response = type("Response", (), {"status_code": 503})()
            raise error

        client.update_bucket_retention = unavailable
        with self.assertRaises(OSError):
            schema.sync(client, self.config, safe=True, confirmed={"ems_raw": 14 * 86400})

    def test_a_longer_retention_is_applied_without_asking(self):
        client = FakeInfluxClient()
        schema.sync(client, self.config)
        client.buckets["ems_1h"] = 30 * 86400
        client.calls.clear()

        schema.sync(client, self.config, safe=True)

        self.assertEqual(client.buckets["ems_1h"], 1825 * 86400)
        self.assertNotIn("has_points_before", [call[0] for call in client.calls])

    def test_a_task_switched_off_by_hand_is_left_as_it_is_flux_and_all(self):
        client = FakeInfluxClient()
        schema.sync(client, self.config)
        ids = {task["name"]: task_id for task_id, task in client.tasks.items()}
        off = client.tasks[ids["ems-downsample-1m"]]
        off["status"] = "inactive"
        off["flux"] = "// an earlier version's flux"
        client.calls.clear()

        report = schema.sync(client, self.config, safe=True)

        self.assertEqual(client.calls, [])
        self.assertEqual((off["status"], off["flux"]), ("inactive", "// an earlier version's flux"))
        actions = {task["name"]: task["action"] for task in report["tasks"]}
        self.assertEqual(actions["ems-downsample-1m"], "kept")
        self.assertEqual(actions["ems-downsample-1h"], "unchanged")

    def test_a_flux_influxdb_hands_back_with_other_line_ends_or_trailing_blanks_is_not_written_again(self):
        client = FakeInfluxClient()
        schema.sync(client, self.config)
        for task in client.tasks.values():
            task["flux"] = "\n" + "\r\n".join(line + "  " for line in task["flux"].splitlines()) + "\n\n"
        client.calls.clear()

        report = schema.sync(client, self.config, safe=True)

        self.assertEqual(client.calls, [])
        self.assertEqual({task["action"] for task in report["tasks"]}, {"unchanged"})

    def test_a_task_an_earlier_version_wrote_gets_this_version_s_flux_and_keeps_its_status(self):
        client = FakeInfluxClient()
        schema.sync(client, self.config)
        current = {task["name"]: dict(task) for task in client.tasks.values()}
        older = {name: task_id for task_id, task in client.tasks.items() for name in [task["name"]]}
        for name in ("ems-downsample-5m", "ems-downsample-1m:battery"):
            client.tasks[older[name]]["flux"] = current[name]["flux"].replace('"flow_w"', '"power_w"').replace("mean", "last", 1)
        client.calls.clear()

        report = schema.sync(client, self.config, safe=True)

        self.assertEqual(
            sorted(client.calls),
            [("update_task", "ems-downsample-1m:battery", None), ("update_task", "ems-downsample-5m", None)],
        )
        self.assertEqual({task["name"]: task["flux"] for task in client.tasks.values()}, {name: task["flux"] for name, task in current.items()})
        self.assertEqual({task["status"] for task in client.tasks.values()}, {"active"})
        actions = {task["name"]: task["action"] for task in report["tasks"]}
        self.assertEqual(actions["ems-downsample-5m"], "updated")
        self.assertEqual(actions["ems-downsample-1m:battery"], "updated")
        self.assertEqual(actions["ems-downsample-1h"], "unchanged")
        self.assertEqual(schema.sync(client, self.config, safe=True)["tasks"], [
            {"name": task["name"], "action": "unchanged"} for task in report["tasks"]
        ])

    def test_it_retires_nothing(self):
        client = FakeInfluxClient()
        schema.sync(client, self.config)
        trimmed = {**self.config, "downsampling": self.config["downsampling"][:1]}
        client.calls.clear()

        report = schema.sync(client, trimmed, safe=True)

        self.assertEqual(report["disabled_tasks"], [])
        self.assertTrue(all(task["status"] == "active" for task in client.tasks.values()))


class TelemetryArrivingTest(unittest.TestCase):
    """A complete schema says nothing about writes InfluxDB refuses."""

    def setUp(self):
        self.config = normalize_influxdb_config({"enabled": True, "bucket_prefix": "ems"})
        self.client = FakeInfluxClient()
        schema.sync(self.client, self.config)

    def test_status_names_the_newest_raw_point(self):
        self.client.latest["ems_raw"] = "2026-10-20T18:00:00Z"

        report = schema.status(self.client, self.config)

        self.assertTrue(report["raw_checked"])
        self.assertEqual(report["raw_latest"], "2026-10-20T18:00:00Z")
        self.assertEqual(report["raw_bucket"], "ems_raw")
        self.assertEqual(report["raw_window_seconds"], 15 * 60)

    def test_no_point_in_the_window_is_reported_as_none(self):
        report = schema.status(self.client, self.config)

        self.assertTrue(report["raw_checked"])
        self.assertIsNone(report["raw_latest"])

    def test_a_throttled_writer_gets_a_window_of_three_intervals(self):
        throttled = {**self.config, "raw_write_interval_seconds": 600}
        self.client.calls.clear()

        report = schema.status(self.client, throttled)

        self.assertEqual(report["raw_window_seconds"], 1800)
        self.assertIn(("latest_point_time", "ems_raw", 1800), self.client.calls)

    def test_a_query_that_fails_is_not_a_missing_point(self):
        def failing(name, seconds_back):
            raise ConnectionError("query timed out")

        self.client.latest_point_time = failing
        report = schema.status(self.client, self.config)

        self.assertFalse(report["raw_checked"])
        self.assertIsNone(report["raw_latest"])

    def test_a_missing_raw_bucket_is_not_asked(self):
        del self.client.buckets["ems_raw"]
        self.client.calls.clear()

        report = schema.status(self.client, self.config)

        self.assertFalse(report["raw_checked"])
        self.assertNotIn("latest_point_time", [call[0] for call in self.client.calls])


class FluxBuildTest(unittest.TestCase):
    def test_flux_contains_buckets_window_and_org(self):
        config = normalize_influxdb_config(
            {"enabled": True, "bucket_prefix": "ems", "org": "myorg"}
        )
        entry = {"source": "raw", "target": "1m", "window": "1m"}
        flux = schema.build_downsample_flux(config, entry)
        self.assertIn('option task = {name: "ems-downsample-1m", every: 1m}', flux)
        self.assertIn('from(bucket: "ems_raw")', flux)
        self.assertIn('to(bucket: "ems_1m", org: "myorg")', flux)
        self.assertIn("fn: mean", flux)
        self.assertIn("fn: last", flux)


class StatusTest(unittest.TestCase):
    def test_status_reports_missing_and_health(self):
        config = normalize_influxdb_config(
            {"enabled": True, "bucket_prefix": "ems"}
        )
        client = FakeInfluxClient()
        # create only the raw bucket, and one failing task
        client.ensure_bucket_retention("ems_raw", 14 * 86400)
        client.tasks["t-x"] = {
            "id": "t-x",
            "name": "ems-downsample-1m",
            "status": "active",
            "lastRunStatus": "failed",
            "every": "1m",
        }
        report = schema.status(client, config)
        self.assertFalse(report["healthy"])
        self.assertIn("ems_1m", report["missing_buckets"])
        self.assertEqual(len(report["tasks"]), 1)

    def test_status_marks_a_confirmed_retention_still_to_come(self):
        config = normalize_influxdb_config({"enabled": True, "bucket_prefix": "ems"})
        client = FakeInfluxClient()
        schema.sync(client, config)
        client.buckets["ems_raw"] = 0
        client.buckets["ems_1m"] = 0

        report = schema.status(client, config, confirmed={"ems_raw": 14 * 86400, "ems_1m": 7 * 86400})

        marks = {bucket["name"]: bucket["confirmed_retention"] for bucket in report["buckets"]}
        self.assertEqual(marks, {"ems_raw": True, "ems_1m": False, "ems_5m": False, "ems_1h": False, "ems_30m": False, "ems_forecast": False})

    def test_a_half_synced_schema_is_not_healthy(self):
        """Only the raw bucket and no task used to read as healthy."""

        config = normalize_influxdb_config({"enabled": True, "bucket_prefix": "ems"})
        client = FakeInfluxClient()
        client.ensure_bucket_retention("ems_raw", 14 * 86400)

        report = schema.status(client, config)

        self.assertFalse(report["healthy"])
        self.assertEqual(report["missing_tasks"], schema.planned_task_names(config))

    def test_a_complete_schema_is_healthy(self):
        config = normalize_influxdb_config({"enabled": True, "bucket_prefix": "ems"})
        client = FakeInfluxClient()
        schema.sync(client, config)

        report = schema.status(client, config)

        self.assertEqual(report["missing_buckets"], [])
        self.assertEqual(report["missing_tasks"], [])
        self.assertTrue(report["healthy"])


if __name__ == "__main__":
    unittest.main()


class PruneTest(unittest.TestCase):
    """``influx prune`` removes what ``influx sync`` retired, and nothing else."""

    def setUp(self):
        self.config = normalize_influxdb_config(
            {"enabled": True, "bucket_prefix": "ems"}
        )
        self.reduced = normalize_influxdb_config(
            {
                "enabled": True,
                "bucket_prefix": "ems",
                "downsampling": [
                    {"source": "raw", "target": "1m", "window": "1m"},
                    {"source": "1m", "target": "5m", "window": "5m"},
                ],
            }
        )

    def _retired(self, client):
        """A task the config no longer names, disabled by a sync."""

        schema.sync(client, self.config)
        schema.sync(client, self.reduced)
        return next(
            t for t in client.tasks.values() if t["name"] == "ems-downsample-1h"
        )

    def test_prune_removes_a_task_that_sync_retired(self):
        client = FakeInfluxClient()
        retired = self._retired(client)

        report = schema.prune(client, self.reduced)

        self.assertNotIn(retired["id"], client.tasks)
        self.assertIn(
            {
                "name": "ems-downsample-1h",
                "action": "deleted",
                "reason": "not_configured",
            },
            report["tasks"],
        )

    def test_prune_leaves_every_configured_task_in_place(self):
        client = FakeInfluxClient()
        self._retired(client)

        schema.prune(client, self.reduced)

        self.assertEqual(
            sorted(t["name"] for t in client.tasks.values()),
            ["ems-downsample-1m", "ems-downsample-1m:battery", "ems-downsample-1m:cells", "ems-downsample-30m", "ems-downsample-5m", "ems-downsample-5m:battery", "ems-downsample-5m:cells"],
        )

    def test_a_task_the_config_still_wants_survives_being_disabled_by_hand(self):
        """Disabling one by hand is how an operator pauses it, not retires it."""

        client = FakeInfluxClient()
        schema.sync(client, self.config)
        paused = next(
            t for t in client.tasks.values() if t["name"] == "ems-downsample-5m"
        )
        paused["status"] = "inactive"

        report = schema.prune(client, self.config)

        self.assertIn(paused["id"], client.tasks)
        self.assertEqual(report["tasks"], [])

    def test_an_obsolete_task_that_is_still_running_is_kept(self):
        """Deleting one mid-write would make prune the destructive step.

        Sync is what stops a task; prune only clears what sync already stopped.
        """

        client = FakeInfluxClient()
        schema.sync(client, self.config)

        report = schema.prune(client, self.reduced)

        self.assertEqual(
            [t for t in report["tasks"] if t["action"] != "kept"], []
        )
        self.assertIn(
            {
                "name": "ems-downsample-1h",
                "action": "kept",
                "reason": "still_active",
            },
            report["tasks"],
        )
        self.assertEqual(
            [c for c in client.calls if c[0] == "delete_task"], []
        )

    def test_a_disabled_duplicate_goes_and_the_survivor_stays(self):
        client = FakeInfluxClient()
        schema.sync(client, self.config)
        original = next(
            t for t in client.tasks.values() if t["name"] == "ems-downsample-1m"
        )
        client.tasks["t-99"] = dict(original, id="t-99")
        schema.sync(client, self.config)

        report = schema.prune(client, self.config)

        self.assertNotIn("t-99", client.tasks)
        self.assertIn(original["id"], client.tasks)
        self.assertIn(
            {
                "name": "ems-downsample-1m",
                "action": "deleted",
                "reason": "duplicate",
            },
            report["tasks"],
        )

    def test_prune_never_touches_a_task_it_does_not_own(self):
        client = FakeInfluxClient()
        schema.sync(client, self.config)
        client.tasks["foreign"] = {
            "id": "foreign",
            "name": "other-downsample-1h",
            "flux": "",
            "status": "inactive",
        }

        schema.prune(client, self.reduced)

        self.assertIn("foreign", client.tasks)

    def test_a_task_without_an_id_is_left_alone(self):
        """There is nothing to address a delete to, and guessing is worse."""

        client = FakeInfluxClient()
        retired = self._retired(client)
        client.tasks["ghost"] = {
            "id": None,
            "name": "ems-downsample-1h",
            "flux": "",
            "status": "inactive",
        }

        report = schema.prune(client, self.reduced)

        # The addressable copy goes; the one that cannot be addressed stays.
        self.assertNotIn(retired["id"], client.tasks)
        self.assertIn("ghost", client.tasks)
        self.assertEqual(
            [t["action"] for t in report["tasks"] if t["name"] == "ems-downsample-1h"], ["deleted"]
        )

    def test_a_second_prune_has_nothing_left_to_do(self):
        client = FakeInfluxClient()
        self._retired(client)
        schema.prune(client, self.reduced)
        client.calls.clear()

        report = schema.prune(client, self.reduced)

        self.assertEqual(report["tasks"], [])
        self.assertEqual(client.calls, [])

    def test_a_dry_run_deletes_nothing(self):
        client = FakeInfluxClient()
        retired = self._retired(client)

        schema.prune(client, self.reduced, dry_run=True)

        self.assertIn(retired["id"], client.tasks)
        self.assertEqual([c for c in client.calls if c[0] == "delete_task"], [])

    def test_a_dry_run_names_what_it_would_delete(self):
        client = FakeInfluxClient()
        self._retired(client)

        report = schema.prune(client, self.reduced, dry_run=True)

        self.assertIn(
            {
                "name": "ems-downsample-1h",
                "action": "would_delete",
                "reason": "not_configured",
            },
            report["tasks"],
        )

    def test_a_config_caused_duplicate_keeps_its_own_reason(self):
        """The same reason vocabulary as sync, so the two reports agree."""

        client = FakeInfluxClient()
        repeated = normalize_influxdb_config(
            {
                "enabled": True,
                "bucket_prefix": "ems",
                "downsampling": [
                    {"source": "raw", "target": "1m", "window": "1m"},
                    {"source": "raw", "target": "1m", "window": "1m"},
                ],
            }
        )
        schema.sync(client, self.config)
        original = next(
            t for t in client.tasks.values() if t["name"] == "ems-downsample-1m"
        )
        client.tasks["t-99"] = dict(original, id="t-99")
        schema.sync(client, repeated)

        report = schema.prune(client, repeated)

        self.assertIn(
            {
                "name": "ems-downsample-1m",
                "action": "deleted",
                "reason": "duplicate_target",
            },
            report["tasks"],
        )

    def test_sync_then_prune_leaves_the_graveyard_empty(self):
        """The whole point: a retired task stops being reported forever."""

        client = FakeInfluxClient()
        self._retired(client)

        schema.prune(client, self.reduced)
        report = schema.sync(client, self.reduced)

        self.assertEqual(report["disabled_tasks"], [])

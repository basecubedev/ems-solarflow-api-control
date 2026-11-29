# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
import json
from types import SimpleNamespace
import threading
import logging
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

import pytest

from ems.config import normalize_influxdb_config
from ems.history import (
    HistoryResult,
    SqliteHistoryProvider,
    create_history_provider,
    decimate_history_result,
)
from ems.history import influx_provider
from ems.history.provider import normalize_series
from ems.history.influx_provider import (
    InfluxHistoryProvider,
    build_device_filter,
    build_field_flux,
    parse_series_csv,
    resolve_query_bucket,
    select_query_profile,
)


def _utc(year, month, day, hour=0, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


class FactoryTest(unittest.TestCase):
    def test_defaults_to_sqlite(self):
        cfg = normalize_influxdb_config({"enabled": False})
        provider = create_history_provider(cfg, "data/x.sqlite")
        self.assertIsInstance(provider, SqliteHistoryProvider)

    def test_influx_when_enabled(self):
        cfg = normalize_influxdb_config({"enabled": True, "token": "t"})
        provider = create_history_provider(
            cfg, "data/x.sqlite", influx_client=object()
        )
        self.assertIsInstance(provider, InfluxHistoryProvider)


class SqliteProviderTest(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".sqlite")
        os.close(fd)
        con = sqlite3.connect(self.db_path)
        con.execute(
            "CREATE TABLE snapshots (timestamp TEXT PRIMARY KEY, payload TEXT)"
        )
        base = _utc(2024, 1, 1, 12, 0)
        for i in range(3):
            ts = (base + timedelta(minutes=i)).isoformat()
            payload = {
                "timestamp": ts,
                "pv_total_w": 100 + i,
                "inverter_output_w": 50 + i,
                "battery_power_w": -20 + i,
                "average_soc": 80 + i,
                "controller": {"commanded_total_w": 200 + i},
            }
            con.execute(
                "INSERT INTO snapshots VALUES (?, ?)", (ts, json.dumps(payload))
            )
        con.commit()
        con.close()

    def tearDown(self):
        os.unlink(self.db_path)

    def test_available(self):
        self.assertTrue(SqliteHistoryProvider(self.db_path).available())
        self.assertFalse(SqliteHistoryProvider("/nope/x.sqlite").available())

    def test_query_default_series(self):
        provider = SqliteHistoryProvider(self.db_path)
        result = provider.query(_utc(2024, 1, 1, 11), _utc(2024, 1, 1, 13))
        self.assertEqual(result.source, "sqlite")
        self.assertEqual(len(result.time), 3)
        self.assertEqual(set(result.series), {"pv", "output", "battery"})
        self.assertEqual(result.series["pv"], [100.0, 101.0, 102.0])

    def test_query_dotted_field_and_custom_series(self):
        provider = SqliteHistoryProvider(self.db_path)
        result = provider.query(
            _utc(2024, 1, 1, 11),
            _utc(2024, 1, 1, 13),
            series=["target", "soc"],
        )
        self.assertEqual(result.series["target"], [200.0, 201.0, 202.0])
        self.assertEqual(result.series["soc"], [80.0, 81.0, 82.0])

    def test_query_time_window_excludes_out_of_range(self):
        provider = SqliteHistoryProvider(self.db_path)
        result = provider.query(
            _utc(2024, 1, 1, 12, 1), _utc(2024, 1, 1, 13)
        )
        self.assertEqual(len(result.time), 2)

    def test_unavailable_provider_returns_empty_result(self):
        provider = SqliteHistoryProvider("/nope/x.sqlite")
        result = provider.query(_utc(2024, 1, 1), _utc(2024, 1, 2))
        self.assertTrue(result.meta.get("unavailable"))
        self.assertEqual(result.time, [])


class DecimateTest(unittest.TestCase):
    def _result(self, count):
        return HistoryResult(
            source="sqlite",
            start=_utc(2026, 1, 1),
            end=_utc(2026, 1, 2),
            window="raw",
            time=list(range(count)),
            series={"pv": list(range(count)), "output": list(range(count))},
        )

    def test_no_op_when_under_limit(self):
        result = decimate_history_result(self._result(100), max_points=2000)
        self.assertEqual(len(result.time), 100)
        self.assertNotIn("decimated", result.meta)

    def test_caps_points_and_keeps_last(self):
        result = decimate_history_result(self._result(10000), max_points=2000)
        self.assertLessEqual(len(result.time), 2000)
        self.assertEqual(len(result.series["pv"]), len(result.time))
        self.assertEqual(len(result.series["output"]), len(result.time))
        self.assertEqual(result.time[0], 0)
        self.assertEqual(result.time[-1], 9999)  # last sample preserved
        self.assertTrue(result.meta["decimated"])
        self.assertEqual(result.meta["point_count"], len(result.time))


class QueryProfileTest(unittest.TestCase):
    def setUp(self):
        self.cfg = normalize_influxdb_config({"enabled": True})

    def test_select_profile_picks_smallest_covering(self):
        profiles = self.cfg["query_profiles"]
        profile_1h = select_query_profile(profiles, 3600)
        self.assertEqual(profile_1h["bucket"], "raw")  # 1h -> 1h profile
        self.assertEqual(profile_1h["window"], "1s")
        self.assertEqual(
            select_query_profile(profiles, 4 * 3600)["bucket"], "raw"
        )  # 4h -> 6h profile
        self.assertEqual(
            select_query_profile(profiles, 4 * 3600)["window"], "10s"
        )
        self.assertEqual(
            select_query_profile(profiles, 20 * 3600)["bucket"], "1m"
        )  # 20h -> 24h profile
        self.assertEqual(
            select_query_profile(profiles, 20 * 86400)["bucket"], "5m"
        )  # 20d -> 30d profile

    def test_select_profile_falls_back_to_coarsest(self):
        profiles = self.cfg["query_profiles"]
        self.assertEqual(
            select_query_profile(profiles, 1000 * 86400)["bucket"], "1h"
        )

    def test_select_profile_none_when_empty(self):
        self.assertIsNone(select_query_profile([], 3600))

    def test_resolve_query_bucket(self):
        bucket_key, window = resolve_query_bucket(self.cfg, 3600)
        self.assertEqual((bucket_key, window), ("raw", "1s"))

    def test_resolve_query_bucket_6h_uses_coarser_window(self):
        bucket_key, window = resolve_query_bucket(self.cfg, 6 * 3600)
        self.assertEqual((bucket_key, window), ("raw", "10s"))

    def test_zoom_style_small_range_selects_finer_bucket_than_wide_range(self):
        # A wide 30d view uses a coarse bucket; zooming into a sub-1h window must
        # resolve to the fine raw bucket with the small 1s window (the backend
        # stays the source of truth for bucket selection when the frontend
        # re-queries the zoomed range from end - start).
        wide_bucket, _ = resolve_query_bucket(self.cfg, 30 * 86400)
        self.assertEqual(wide_bucket, "5m")
        # Zoom into 45 minutes -> 1h raw/1s detail profile.
        zoom_bucket, zoom_window = resolve_query_bucket(self.cfg, 45 * 60)
        self.assertEqual((zoom_bucket, zoom_window), ("raw", "1s"))
        # Zoom into 2 hours -> 6h raw/10s profile.
        zoom2_bucket, zoom2_window = resolve_query_bucket(self.cfg, 2 * 3600)
        self.assertEqual((zoom2_bucket, zoom2_window), ("raw", "10s"))


    def test_a_zoom_into_days_older_than_a_bucket_keeps_reads_the_finest_bucket_that_still_has_them(self):
        day = 86400
        self.assertEqual(resolve_query_bucket(self.cfg, 3600, age_seconds=13 * day), ("raw", "1s"))
        self.assertEqual(resolve_query_bucket(self.cfg, 3600, age_seconds=20 * day), ("1m", "1m"))
        self.assertEqual(resolve_query_bucket(self.cfg, 2 * 3600, age_seconds=100 * day), ("5m", "5m"))
        self.assertEqual(resolve_query_bucket(self.cfg, 20 * 3600, age_seconds=400 * day), ("1h", "1h"))
        self.assertEqual(resolve_query_bucket(self.cfg, 3600, age_seconds=4000 * day), ("1h", "1h"))

    def test_a_window_a_second_longer_than_a_profile_by_rounding_keeps_that_profile(self):
        self.assertEqual(resolve_query_bucket(self.cfg, 86400 + 1), ("1m", "1m"))
        self.assertEqual(resolve_query_bucket(self.cfg, 3600 + 2), ("raw", "1s"))
        self.assertEqual(resolve_query_bucket(self.cfg, 86400 + 61), ("5m", "5m"))

    def test_a_window_without_a_time_zone_is_taken_as_utc(self):
        naive = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=20)
        self.assertAlmostEqual(influx_provider.window_age_seconds(naive), 20 * 86400, delta=5)

    def test_a_raw_bucket_kept_for_months_serves_a_zoom_into_them(self):
        cfg = normalize_influxdb_config({"enabled": True, "retention": {"raw_days": 92}})
        self.assertEqual(resolve_query_bucket(cfg, 3600, age_seconds=60 * 86400), ("raw", "1s"))
        forever = normalize_influxdb_config({"enabled": True, "retention": {"raw_days": 0}})
        self.assertEqual(resolve_query_bucket(forever, 3600, age_seconds=600 * 86400), ("raw", "1s"))

    def test_the_bucket_a_window_reads_counts_from_its_start(self):
        provider = InfluxHistoryProvider(normalize_influxdb_config({"enabled": True, "bucket_prefix": "ems"}), client=FakeQueryClient({}))
        start = datetime.now(timezone.utc) - timedelta(days=20)
        self.assertEqual(provider.bucket_for_range(start, start + timedelta(hours=1)), "ems_1m")
        recent = datetime.now(timezone.utc) - timedelta(hours=2)
        self.assertEqual(provider.bucket_for_range(recent, recent + timedelta(hours=1)), "ems_raw")
        result = provider.query(start, start + timedelta(hours=1), series=["pv"])
        self.assertEqual(result.meta["bucket"], "ems_1m")


class DeviceFilterTest(unittest.TestCase):
    def test_no_devices_yields_empty_clause(self):
        self.assertEqual(build_device_filter(None), "")
        self.assertEqual(build_device_filter([]), "")

    def test_single_device(self):
        clause = build_device_filter(["WR1"])
        self.assertIn('r.device == "WR1"', clause)

    def test_multiple_devices_use_or(self):
        clause = build_device_filter(["WR1", "WR2"])
        self.assertIn('r.device == "WR1" or r.device == "WR2"', clause)

    def test_device_name_is_escaped(self):
        clause = build_device_filter(['WR"x'])
        self.assertIn(r'r.device == "WR\"x"', clause)

    def test_field_flux_includes_device_filter_when_scoped(self):
        flux = build_field_flux(
            "ems_raw", "zendure_device", "solar", "1m",
            _utc(2024, 1, 1), _utc(2024, 1, 2),
            devices=["WR1"], device_scoped=True, collapse="sum",
        )
        self.assertIn('from(bucket: "ems_raw")', flux)
        self.assertIn('r.device == "WR1"', flux)
        self.assertIn("aggregateWindow(every: 1m", flux)
        self.assertIn("|> sum()", flux)
        self.assertIn("2024-01-01T00:00:00Z", flux)

    def test_field_flux_skips_device_filter_when_not_scoped(self):
        flux = build_field_flux(
            "ems_raw", "shelly_meter", "house_load", "1m",
            _utc(2024, 1, 1), _utc(2024, 1, 2),
            devices=["WR1"], device_scoped=False, collapse="mean",
        )
        self.assertNotIn("r.device", flux)
        self.assertIn("|> mean()", flux)


SAMPLE_CSV = (
    ",result,table,_time,_value,_field,_measurement\r\n"
    ",_result,0,2024-01-01T00:00:00Z,100,solar,zendure_device\r\n"
    ",_result,0,2024-01-01T00:01:00Z,150,solar,zendure_device\r\n"
)


class CsvParseTest(unittest.TestCase):
    def test_parse_series_csv(self):
        points = parse_series_csv(SAMPLE_CSV)
        epoch0 = int(_utc(2024, 1, 1, 0, 0).timestamp())
        epoch1 = int(_utc(2024, 1, 1, 0, 1).timestamp())
        self.assertEqual(points, {epoch0: 100.0, epoch1: 150.0})


class FakeQueryClient:
    """Returns canned CSV keyed by the _field referenced in the flux."""

    def __init__(self, field_csv):
        self.field_csv = field_csv
        self.queries = []

    def query_raw(self, flux, accept="application/csv"):
        self.queries.append(flux)
        for field, csv_text in self.field_csv.items():
            if f'r._field == "{field}"' in flux:
                return csv_text
        return ",result,table,_time,_value\r\n"


def _csv(field, rows):
    header = ",result,table,_time,_value,_field,_measurement\r\n"
    body = "".join(
        f",_result,0,{ts},{value},{field},zendure_device\r\n"
        for ts, value in rows
    )
    return header + body


class InfluxQueryTest(unittest.TestCase):
    def setUp(self):
        self.cfg = normalize_influxdb_config(
            {"enabled": True, "bucket_prefix": "ems"}
        )

    def test_query_builds_aligned_series(self):
        client = FakeQueryClient(
            {
                "solar": _csv(
                    "solar",
                    [("2024-01-01T00:00:00Z", 100), ("2024-01-01T00:01:00Z", 120)],
                ),
                "output": _csv(
                    "output",
                    [("2024-01-01T00:00:00Z", 60)],
                ),
            }
        )
        provider = InfluxHistoryProvider(self.cfg, client=client)
        result = provider.query(
            _utc(2024, 1, 1, 0, 0),
            _utc(2024, 1, 1, 1, 0),
            series=["pv", "output"],
        )
        self.assertEqual(result.source, "influxdb")
        # union of timestamps from both series
        self.assertEqual(len(result.time), 2)
        self.assertEqual(result.series["pv"], [100.0, 120.0])
        # output has no point at the second timestamp -> None gap
        self.assertEqual(result.series["output"][0], 60.0)
        self.assertIsNone(result.series["output"][1])

    def test_battery_series_is_derived(self):
        client = FakeQueryClient(
            {
                "pack_out": _csv("pack_out", [("2024-01-01T00:00:00Z", 200)]),
                "pack_in": _csv("pack_in", [("2024-01-01T00:00:00Z", 50)]),
            }
        )
        provider = InfluxHistoryProvider(self.cfg, client=client)
        result = provider.query(
            _utc(2024, 1, 1, 0, 0),
            _utc(2024, 1, 1, 1, 0),
            series=["battery"],
        )
        self.assertEqual(result.series["battery"], [150.0])

    def test_grid_series_maps_to_meter_grid_power(self):
        client = FakeQueryClient(
            {"grid_power": _csv("grid_power", [("2024-01-01T00:00:00Z", -120)])}
        )
        provider = InfluxHistoryProvider(self.cfg, client=client)
        result = provider.query(
            _utc(2024, 1, 1, 0, 0),
            _utc(2024, 1, 1, 1, 0),
            series=["grid"],
        )
        self.assertEqual(result.series["grid"], [-120.0])
        self.assertIn('r._measurement == "shelly_meter"', client.queries[0])
        self.assertIn('r._field == "grid_power"', client.queries[0])

    def test_target_series_maps_to_ems_runtime_target_output(self):
        client = FakeQueryClient(
            {"target_output": _csv("target_output", [("2024-01-01T00:00:00Z", 640)])}
        )
        provider = InfluxHistoryProvider(self.cfg, client=client)
        result = provider.query(
            _utc(2024, 1, 1, 0, 0),
            _utc(2024, 1, 1, 1, 0),
            series=["target"],
        )
        self.assertEqual(result.series["target"], [640.0])
        self.assertIn('r._measurement == "ems_runtime"', client.queries[0])
        self.assertIn('r._field == "target_output"', client.queries[0])

    def test_query_uses_profile_bucket(self):
        client = FakeQueryClient({})
        provider = InfluxHistoryProvider(self.cfg, client=client)
        # 20h range -> 24h profile -> 1m bucket
        start = datetime.now(timezone.utc) - timedelta(days=2)
        result = provider.query(start, start + timedelta(hours=20), series=["pv"])
        self.assertEqual(result.meta["bucket"], "ems_1m")
        self.assertTrue(client.queries[0].startswith('from(bucket: "ems_1m")'))


class DeviceSeriesTest(unittest.TestCase):
    """A line per device from one request: ``<series>@<device>``."""

    def setUp(self):
        self.cfg = normalize_influxdb_config({"enabled": True, "bucket_prefix": "ems"})
        self.start = datetime.now(timezone.utc) - timedelta(hours=2)

    def test_a_series_of_one_device_is_named_after_the_series_and_the_device(self):
        from ems.history.provider import device_of_series

        self.assertEqual(device_of_series("soc@Grill"), ("soc", "Grill"))
        self.assertEqual(device_of_series("pack_temp:2@Ter%40asse"), ("pack_temp:2", "Ter@asse"))
        self.assertEqual(device_of_series("pack_temp_max@WR1"), ("pack_temp_max", "WR1"))
        self.assertIsNone(device_of_series("soc"))
        self.assertIsNone(device_of_series("soc@"))
        self.assertIsNone(device_of_series("soc@%20%20"))
        self.assertIsNone(device_of_series("nonsense@WR1"))
        self.assertIsNone(device_of_series("consumer:Wash%40er@WR1"))

    def test_only_the_analytics_backend_keeps_series_of_one_device_and_as_many_as_it_bounds(self):
        from ems.history.provider import MAX_DEVICE_SERIES

        self.assertEqual(normalize_series(["pv", "soc@Grill"]), ["pv"])
        self.assertEqual(normalize_series(["pv", "soc@Grill"], per_device=True), ["pv", "soc@Grill"])
        many = [f"soc@D{index}" for index in range(MAX_DEVICE_SERIES + 10)]
        self.assertEqual(len(normalize_series(many, per_device=True)), MAX_DEVICE_SERIES)

    def test_each_device_series_reads_its_device_alone_and_keeps_its_name(self):
        client = FakeQueryClient({"soc": _csv("soc", [("2024-01-01T00:00:00Z", 40)]), "temp_c": _csv("temp_c", [("2024-01-01T00:00:00Z", 6)])})
        provider = InfluxHistoryProvider(self.cfg, client=client)
        result = provider.query(self.start, self.start + timedelta(hours=1), devices=["Other"], series=["soc@Grill", "pack_temp_max@Ter%40asse", "home@Grill"])
        self.assertEqual(sorted(result.series), ["home@Grill", "pack_temp_max@Ter%40asse", "soc@Grill"])
        self.assertEqual(result.series["soc@Grill"], [40.0])
        self.assertEqual(result.series["home@Grill"], [None])
        soc = next(flux for flux in client.queries if 'r._field == "soc"' in flux)
        self.assertIn('r.device == "Grill"', soc)
        self.assertNotIn('"Other"', soc)
        warmest = next(flux for flux in client.queries if 'r._field == "temp_c"' in flux)
        self.assertIn('r._measurement == "battery_pack"', warmest)
        self.assertIn('r.device == "Ter@asse"', warmest)
        self.assertIn("|> max()", warmest)
        self.assertFalse(any('r._field == "house_load"' in flux for flux in client.queries))

    def test_a_thinned_warmest_pack_and_lowest_cell_of_a_device_keep_their_extremes(self):
        values = [3.3] * 5000
        values[1234] = 2.9
        warm = [5.0] * 5000
        warm[4321] = 31.0
        result = HistoryResult(source="influxdb", start=self.start, end=self.start, window="1s", time=list(range(5000)), series={"cell_low@Grill": list(values), "pack_temp_max@Grill": list(warm), "soc@Grill": list(values)})
        decimate_history_result(result, max_points=100)
        self.assertEqual(min(result.series["cell_low@Grill"]), 2.9)
        self.assertEqual(max(result.series["pack_temp_max@Grill"]), 31.0)
        self.assertEqual(min(result.series["soc@Grill"]), 3.3)

    def test_a_thinned_lane_of_one_device_keeps_whether_it_was_on_at_all(self):
        result = HistoryResult(source="influxdb", start=self.start, end=self.start, window="1s", time=list(range(5000)), series={"heat_state@Grill": [1 if index == 3 else 0 for index in range(5000)]})
        decimate_history_result(result, max_points=100)
        self.assertEqual(max(result.series["heat_state@Grill"]), 1)

    def test_the_lowest_cell_of_a_device_is_the_lowest_of_its_packs(self):
        client = FakeQueryClient({})
        provider = InfluxHistoryProvider(self.cfg, client=client)
        provider.query(self.start, self.start + timedelta(hours=1), series=["cell_low@Grill"])
        lowest = next(flux for flux in client.queries if 'r._field == "cell_min_v"' in flux)
        self.assertIn("fn: min", lowest)
        self.assertIn("|> min()", lowest)
        self.assertNotIn("r.pack ==", lowest)


class EarliestTest(unittest.TestCase):
    """How far back Analytics may move its window: the oldest point any bucket holds."""

    class Oldest(FakeQueryClient):
        def __init__(self, oldest):
            super().__init__({})
            self.oldest = oldest
            self.asked = []
            self.timeouts = []

        def oldest_point_time(self, bucket_name, seconds_back, timeout=None):
            self.asked.append(bucket_name)
            self.timeouts.append(timeout)
            value = self.oldest.get(bucket_name)
            if isinstance(value, Exception):
                raise value
            if callable(value):
                return value()
            return value

    def setUp(self):
        self.cfg = normalize_influxdb_config({"enabled": True, "bucket_prefix": "ems"})
        self.start = datetime.now(timezone.utc) - timedelta(hours=2)

    def test_an_answer_names_the_oldest_point_of_any_bucket(self):
        client = self.Oldest({"ems_raw": 1_760_000_000, "ems_1m": 1_750_000_000, "ems_5m": None, "ems_1h": 1_755_000_000})
        provider = InfluxHistoryProvider(self.cfg, client=client)
        result = provider.query(self.start, self.start + timedelta(hours=1), series=["pv"])
        self.assertEqual(result.meta["earliest"], 1_750_000_000)
        self.assertEqual(sorted(client.asked), ["ems_1h", "ems_1m", "ems_5m", "ems_raw"])

    def test_the_oldest_point_is_asked_again_only_after_ten_minutes(self):
        client = self.Oldest({"ems_raw": 1_760_000_000})
        provider = InfluxHistoryProvider(self.cfg, client=client)
        clock = [1000.0]
        original = influx_provider._now
        influx_provider._now = lambda: clock[0]
        try:
            provider.query(self.start, self.start + timedelta(hours=1), series=["pv"])
            provider.query(self.start, self.start + timedelta(hours=1), series=["pv"])
            self.assertEqual(len(client.asked), 4)
            clock[0] += 601
            provider.query(self.start, self.start + timedelta(hours=1), series=["pv"])
            self.assertEqual(len(client.asked), 8)
        finally:
            influx_provider._now = original

    def test_a_failed_look_leaves_the_answer_without_it(self):
        client = self.Oldest({name: ConnectionError("gone") for name in ("ems_raw", "ems_1m", "ems_5m", "ems_1h")})
        provider = InfluxHistoryProvider(self.cfg, client=client)
        result = provider.query(self.start, self.start + timedelta(hours=1), series=["pv"])
        self.assertIsNone(result.meta["earliest"])
        self.assertEqual(result.meta["bucket"], "ems_raw")

    def _clock(self):
        clock = [1000.0]
        original = influx_provider._now
        influx_provider._now = lambda: clock[0]
        self.addCleanup(setattr, influx_provider, "_now", original)
        return clock

    def test_a_failed_look_is_repeated_after_a_minute_and_said_once_until_one_succeeds(self):
        clock = self._clock()
        client = self.Oldest({"ems_raw": ConnectionError("gone")})
        provider = InfluxHistoryProvider(self.cfg, client=client)
        with self.assertLogs(level="WARNING") as logs:
            provider.earliest()
            provider.earliest()
            clock[0] += 61
            provider.earliest()
            logging.getLogger().warning("end")
        self.assertEqual(client.asked.count("ems_raw"), 2)
        self.assertEqual(sum("analytics_earliest_failed" in line for line in logs.output), 1)
        self.assertEqual(set(client.timeouts), {influx_provider.EARLIEST_TIMEOUT_SECONDS})

    def test_a_bucket_that_is_not_there_holds_nothing_and_is_no_failure(self):
        clock = self._clock()
        missing = ConnectionError("404")
        missing.response = SimpleNamespace(status_code=404)
        client = self.Oldest({"ems_raw": 1_760_000_000, "ems_1h": missing})
        provider = InfluxHistoryProvider(self.cfg, client=client)
        self.assertEqual(provider.earliest(), 1_760_000_000)
        clock[0] += 61
        self.assertEqual(provider.earliest(), 1_760_000_000)
        self.assertEqual(client.asked.count("ems_raw"), 1)

    def test_a_request_while_another_looks_takes_what_is_held_rather_than_looking_too(self):
        looking = threading.Event()
        release = threading.Event()

        def slow():
            looking.set()
            release.wait(5)
            return 1_760_000_000

        client = self.Oldest({"ems_raw": slow})
        provider = InfluxHistoryProvider(self.cfg, client=client)
        first = []
        worker = threading.Thread(target=lambda: first.append(provider.earliest()))
        worker.start()
        self.assertTrue(looking.wait(5))
        self.assertIsNone(provider.earliest())
        release.set()
        worker.join(5)
        self.assertEqual(first, [1_760_000_000])
        self.assertEqual(client.asked.count("ems_raw"), 1)

    def test_a_bucket_not_there_yet_leaves_the_others_answer(self):
        client = self.Oldest({"ems_raw": 1_760_000_000, "ems_1h": ConnectionError("404")})
        provider = InfluxHistoryProvider(self.cfg, client=client)
        result = provider.query(self.start, self.start + timedelta(hours=1), series=["pv"])
        self.assertEqual(result.meta["earliest"], 1_760_000_000)


if __name__ == "__main__":
    unittest.main()


# --- runtime credential wiring: bundled native host ------------------------

from ems import influx_setup as _influx_setup  # noqa: E402
import ems.history.influx_client as _influx_client_mod  # noqa: E402

pytestmark = [
    pytest.mark.integration,
]


def _bundled_provider_config():
    return normalize_influxdb_config(
        {
            "enabled": True,
            "mode": "bundled",
            "bucket_prefix": "ems",
            "url": "http://influxdb:8086",
            "host_url": "http://127.0.0.1:8086",
        }
    )


def test_provider_available_bundled_native_with_secret_file(tmp_path, monkeypatch):
    cfg = _bundled_provider_config()
    monkeypatch.setattr(_influx_setup, "BASE_DIR", str(tmp_path))
    monkeypatch.setenv("EMS_IN_CONTAINER", "0")
    monkeypatch.delenv("INFLUXDB_TOKEN", raising=False)
    _influx_setup.ensure_secret_file(cfg, base_dir=str(tmp_path))

    provider = InfluxHistoryProvider(cfg)
    assert provider.available() is True


def test_provider_unavailable_when_no_token_or_secret(tmp_path, monkeypatch):
    cfg = _bundled_provider_config()
    monkeypatch.setattr(_influx_setup, "BASE_DIR", str(tmp_path))
    monkeypatch.setenv("EMS_IN_CONTAINER", "0")
    monkeypatch.delenv("INFLUXDB_TOKEN", raising=False)
    # No secret file written under tmp_path -> no bundled fallback token.

    provider = InfluxHistoryProvider(cfg)
    assert provider.available() is False


def test_provider_client_uses_resolved_host_url_and_token(tmp_path, monkeypatch):
    cfg = _bundled_provider_config()
    monkeypatch.setattr(_influx_setup, "BASE_DIR", str(tmp_path))
    monkeypatch.setenv("EMS_IN_CONTAINER", "0")
    monkeypatch.delenv("INFLUXDB_TOKEN", raising=False)
    _influx_setup.ensure_secret_file(cfg, base_dir=str(tmp_path))
    secret = _influx_setup.read_secret_file_token(cfg, base_dir=str(tmp_path))

    captured = {}

    class _RecordingClient:
        def __init__(self, url, org, token):
            captured.update(url=url, org=org, token=token)

    monkeypatch.setattr(
        _influx_client_mod, "HistoryInfluxClient", _RecordingClient
    )

    provider = InfluxHistoryProvider(cfg)
    provider.client()
    assert captured["url"] == "http://127.0.0.1:8086"
    assert captured["org"] == cfg["org"]
    assert captured["token"] == secret
    assert secret


def test_a_long_window_is_thinned_and_streamed(tmp_path, monkeypatch):
    """24 h at 5 s is 17,280 snapshots; the chart gets an even subset."""

    import sqlite3
    from datetime import datetime, timedelta, timezone

    from ems.history import provider as provider_mod

    monkeypatch.setattr(provider_mod, "MAX_HISTORY_POINTS", 50)
    path = tmp_path / "dash.sqlite"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE snapshots (timestamp TEXT PRIMARY KEY, payload TEXT)")
    start = datetime(2026, 10, 1, tzinfo=timezone.utc)
    rows = []
    for i in range(1000):
        ts = (start + timedelta(seconds=5 * i)).isoformat()
        rows.append((ts, json.dumps({"timestamp": ts, "grid_power_w": i})))
    con.executemany("INSERT INTO snapshots VALUES (?, ?)", rows)
    con.commit()
    con.close()

    result = provider_mod.SqliteHistoryProvider(str(path)).query(
        start, start + timedelta(hours=2), series=["grid"]
    )

    assert len(result.time) == 50
    assert result.meta["stride"] == 20
    assert result.series["grid"][:3] == [0, 20, 40]


def test_a_thinned_window_reads_only_the_payloads_it_keeps(tmp_path, monkeypatch):
    """Two days took 30 s on a Pi 3 while every payload was read and most dropped."""

    from ems.history import provider as provider_mod

    monkeypatch.setattr(provider_mod, "MAX_HISTORY_POINTS", 50)
    path = tmp_path / "dash.sqlite"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE snapshots (timestamp TEXT PRIMARY KEY, payload TEXT)")
    start = datetime(2026, 10, 1, tzinfo=timezone.utc)
    con.executemany(
        "INSERT INTO snapshots VALUES (?, ?)",
        [
            (ts, json.dumps({"timestamp": ts, "grid_power_w": i}))
            for i, ts in enumerate(
                (start + timedelta(seconds=5 * i)).isoformat() for i in range(1000)
            )
        ],
    )
    con.commit()
    con.close()
    statements = []
    connect = sqlite3.connect

    def tracing(*args, **kwargs):
        traced = connect(*args, **kwargs)
        traced.set_trace_callback(statements.append)
        return traced

    monkeypatch.setattr(provider_mod.sqlite3, "connect", tracing)

    result = provider_mod.SqliteHistoryProvider(str(path)).query(
        start, start + timedelta(hours=2), series=["grid"]
    )

    assert len(result.time) == 50
    assert sum("payload" in statement for statement in statements) == 50


def test_the_system_series_read_nested_fields_and_skip_a_broken_payload(tmp_path):
    path = tmp_path / "dash.sqlite"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE snapshots (timestamp TEXT PRIMARY KEY, payload TEXT)")
    start = datetime(2026, 10, 1, tzinfo=timezone.utc)
    stamps = [(start + timedelta(seconds=5 * i)).isoformat() for i in range(3)]
    con.executemany(
        "INSERT INTO snapshots VALUES (?, ?)",
        [
            (
                stamps[0],
                json.dumps(
                    {
                        "timestamp": stamps[0],
                        "grid_power_w": "12.5",
                        "controller": {"commanded_total_w": 300},
                    }
                ),
            ),
            (stamps[1], "{not json"),
            (stamps[2], json.dumps({"timestamp": stamps[2], "grid_power_w": True})),
        ],
    )
    con.commit()
    con.close()

    result = SqliteHistoryProvider(str(path)).query(
        start, start + timedelta(minutes=1), series=["grid", "target"]
    )

    assert len(result.time) == 2
    assert result.series == {"grid": [12.5, None], "target": [300.0, None]}


def test_a_device_name_cannot_open_a_flux_interpolation():
    from ems.history.influx_provider import build_device_filter

    flux = build_device_filter(["x${string(v: 1)}y"])
    assert "${" not in flux.replace("\\${", "")


def test_a_rejected_token_is_not_cached_past_the_failed_query(monkeypatch):
    import requests

    cfg = normalize_influxdb_config(
        {
            "enabled": True,
            "mode": "external",
            "url": "http://influx.invalid:8086",
            "token_env": "INFLUXDB_TOKEN",
        }
    )
    tokens_used = []

    class _TokenCheckingClient:
        def __init__(self, url, org, token):
            self.token = token

        def query_raw(self, flux):
            tokens_used.append(self.token)
            if self.token != "rotated":
                response = requests.Response()
                response.status_code = 401
                raise requests.HTTPError("401 Unauthorized", response=response)
            return ""

    monkeypatch.setattr(_influx_client_mod, "HistoryInfluxClient", _TokenCheckingClient)
    monkeypatch.setenv("INFLUXDB_TOKEN", "stale")
    provider = InfluxHistoryProvider(cfg)
    start = _utc(2026, 10, 1)
    end = _utc(2026, 10, 1, 1)

    with pytest.raises(requests.HTTPError):
        provider.query(start, end, series=["grid"])

    monkeypatch.setenv("INFLUXDB_TOKEN", "rotated")
    provider.query(start, end, series=["grid"])
    assert tokens_used == ["stale", "rotated"]


def test_the_dashboard_store_thins_to_the_same_point_budget_as_the_provider():
    from dashboard import sqlite_store
    from ems.history import provider

    assert sqlite_store.MAX_HISTORY_POINTS == provider.MAX_HISTORY_POINTS


def test_device_soc_series_leaves_out_a_device_without_packs():
    """The SQLite path must agree with Influx, which stores no SoC for it."""

    from ems.history.provider import _device_series_value

    payload = {"devices": {
        "Pro": {"soc": 80, "soc_reported": True},
        "SF800": {"soc": 0, "soc_reported": False, "output_w": 600},
    }}

    assert _device_series_value(payload, "soc", ["Pro", "SF800"]) == 80
    assert _device_series_value(payload, "soc", ["SF800"]) is None

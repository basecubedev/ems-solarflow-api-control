# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The analytics schema keeps what the forecast learns from and writes to.

The forecast learns from years of history, longer than the 5-minute bucket
keeps, so the schema carries a half-hour bucket fed from the 5-minute one
beside the operator's own downsampling chain, and a bucket for the weather,
the learned model and the issued forecasts. Both keep their data ten years
unless the operator says otherwise.
"""

import pytest

from ems.config import normalize_influxdb_config
from ems.history import schema

pytestmark = pytest.mark.unit


def _config(**overrides):
    return normalize_influxdb_config({"enabled": True, "bucket_prefix": "ems", **overrides})


def test_the_default_chain_gets_a_half_hour_bucket_fed_from_five_minutes_and_a_forecast_bucket():
    config = _config()

    buckets = schema.planned_buckets(config)

    assert list(buckets) == ["raw", "1m", "5m", "1h", "30m", "forecast"]
    assert buckets["30m"] == buckets["forecast"] == 3650 * 86400
    assert schema.half_hour_step(config) == {"source": "5m", "target": "30m", "window": "30m"}
    assert "ems-downsample-30m" in schema.planned_task_names(config)
    assert "ems-downsample-30m:cells" not in schema.planned_task_names(config)


def test_the_half_hour_task_averages_the_five_minute_bucket_into_half_hours():
    flux = dict(task for _entry, tasks in schema.planned_steps(_config()) for task in tasks)["ems-downsample-30m"]

    assert 'option task = {name: "ems-downsample-30m", every: 30m}' in flux
    assert 'from(bucket: "ems_5m")' in flux
    assert 'to(bucket: "ems_30m", org: "ems")' in flux
    assert "aggregateWindow(every: 30m, fn: mean" in flux
    assert '"house_load"' in flux and '"solar1"' in flux and '"soc_limit"' in flux


def test_the_half_hour_step_runs_after_the_bucket_it_reads():
    targets = [entry["target"] for entry, _tasks in schema.planned_steps(_config())]

    assert targets.index("30m") > targets.index("5m")


def test_without_a_five_minute_bucket_there_is_no_half_hour_step_but_still_a_forecast_bucket():
    config = _config(downsampling=[{"source": "raw", "target": "1m", "window": "1m"}])

    assert schema.half_hour_step(config) is None
    assert list(schema.planned_buckets(config)) == ["raw", "1m", "forecast"]
    assert not any("30m" in name for name in schema.planned_task_names(config))


def test_a_chain_that_already_makes_half_hours_gets_no_second_step():
    config = _config(
        downsampling=[
            {"source": "raw", "target": "5m", "window": "5m"},
            {"source": "5m", "target": "30m", "window": "30m"},
        ]
    )

    assert schema.half_hour_step(config) is None
    assert schema.planned_task_names(config).count("ems-downsample-30m") == 1


def test_the_operator_sets_how_long_both_keep_their_data():
    config = _config(retention={"thirty_minute_days": 730, "forecast_days": 0})

    buckets = schema.planned_buckets(config)

    assert buckets["30m"] == 730 * 86400
    assert buckets["forecast"] == 0


def test_how_far_the_history_reaches_is_asked_of_the_telemetry_buckets_only():
    assert schema.telemetry_bucket_names(_config()) == ["ems_raw", "ems_1m", "ems_5m", "ems_1h", "ems_30m"]


def test_a_schema_without_the_forecast_plans_neither_its_buckets_nor_its_task():
    config = schema.with_forecast_schema(_config(), False)

    assert list(schema.planned_buckets(config)) == ["raw", "1m", "5m", "1h"]
    assert "ems-downsample-30m" not in schema.planned_task_names(config)
    assert schema.half_hour_step(config) is None
    assert list(schema.planned_buckets(schema.with_forecast_schema(config, True)))[-2:] == ["30m", "forecast"]


def test_a_sync_without_the_forecast_creates_none_of_its_parts_and_keeps_the_ones_there():
    from tests.test_history_schema import FakeInfluxClient

    client = FakeInfluxClient()
    schema.sync(client, _config(), safe=True)
    kept = {task["name"]: task["status"] for task in client.tasks.values()}

    schema.sync(client, schema.with_forecast_schema(_config(), False), safe=True)
    report = schema.prune(client, schema.with_forecast_schema(_config(), False), dry_run=True)

    assert {"ems_30m", "ems_forecast"} <= set(client.buckets)
    assert {task["name"]: task["status"] for task in client.tasks.values()} == kept
    assert "ems-downsample-30m" not in str(report)

    fresh = FakeInfluxClient()
    schema.sync(fresh, schema.with_forecast_schema(_config(), False), safe=True)
    assert not {"ems_30m", "ems_forecast"} & set(fresh.buckets)
    assert "ems-downsample-30m" not in {task["name"] for task in fresh.tasks.values()}


def test_the_status_of_a_schema_without_the_forecast_misses_none_of_its_parts():
    from tests.test_history_schema import FakeInfluxClient

    client = FakeInfluxClient()
    schema.sync(client, schema.with_forecast_schema(_config(), False), safe=True)

    status = schema.status(client, schema.with_forecast_schema(_config(), False))

    assert "ems_30m" not in str(status.get("missing_buckets", status)) and "ems_forecast" not in str(status)

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The downsampled buckets are recomputed from the raw data once after their Flux changed (ems.history.backfill).

A task aggregates only the window that just ended, so fields a newer Flux
carries -- the battery's condition, the AC charging -- reach the coarser
buckets only from the update on, and a chart wider than six hours, which reads
those buckets, showed them missing before. These tests hold the EMS to
recomputing each step once over the time the raw bucket covers, in order,
in pieces that never split a window, and to going on after a stop or a failure
where it stopped.
"""

import logging
import re
import threading
from types import SimpleNamespace

import pytest

from ems.config import normalize_influxdb_config
from ems.history import backfill, schema
from ems.history.backfill import fingerprint, piece_flux, run
from ems.history.influx_client import epoch_seconds
from ems.history.schema_keeper import InfluxSchemaKeeper, RECHECK_SECONDS, start_schema_keeper
from tests.test_history_schema import FakeInfluxClient

pytestmark = [
    pytest.mark.unit,
]

CONFIG = normalize_influxdb_config({"enabled": True, "bucket_prefix": "ems"})
HOUR = 3600
NOW = 1_764_300_000 + 1234
RANGE = re.compile(r"range\(start: (\S+), stop: (\S+)\)")


class Recording(FakeInfluxClient):
    """A fake InfluxDB whose raw bucket starts at ``oldest`` and that records each backfill query."""

    def __init__(self, oldest=NOW - 3 * HOUR, fail_at=None):
        super().__init__()
        self.oldest = oldest
        self.fail_at = fail_at
        self.queries = []

    def oldest_point_time(self, bucket_name, seconds_back, timeout=None):
        assert bucket_name in ("ems_raw", "ems_5m")
        assert timeout == backfill.QUERY_TIMEOUT_SECONDS
        return self.oldest

    def run_flux(self, flux, timeout):
        if self.fail_at is not None and len(self.queries) == self.fail_at:
            self.fail_at = None
            raise ConnectionError("InfluxDB went away")
        bucket = re.search(r'to\(bucket: "([^"]+)"', flux).group(1)
        start, stop = (epoch_seconds(value) for value in RANGE.search(flux).groups())
        self.queries.append((bucket, start, stop))


def pieces(client, bucket):
    return sorted({(start, stop) for name, start, stop in client.queries if name == bucket})


def steps(config=CONFIG):
    return {entry["target"]: fingerprint(tasks) for entry, tasks in schema.planned_steps(config)}


def test_a_piece_runs_each_task_once_over_its_window_and_sends_nothing_back():
    for entry, tasks in schema.planned_steps(CONFIG):
        for name, flux in tasks:
            piece = piece_flux(flux, NOW - HOUR, NOW)
            assert "option task" not in piece
            assert "task.every" not in piece
            assert piece.count("|> range(") == flux.count("|> range(") > 0
            assert set(RANGE.findall(piece)) == {("2025-11-28T02:40:34Z", "2025-11-28T03:40:34Z")}
            assert piece.count("|> to(") == piece.count("|> filter(fn: (r) => false)")
            names = re.findall(r'\|> yield\(name: "([^"]+)"\)', piece)
            assert len(names) == len(set(names)) == piece.count("|> to(")
            assert f'to(bucket: "ems_{entry["target"]}"' in piece


def test_a_flux_without_the_task_range_is_refused_rather_than_run_over_everything():
    with pytest.raises(ValueError):
        piece_flux('from(bucket: "ems_raw")\n  |> range(start: 0)\n  |> to(bucket: "ems_1m")\n', NOW - HOUR, NOW)


def test_an_installation_never_recomputed_gets_each_step_once_in_order_over_what_raw_holds(tmp_path):
    client = Recording(oldest=NOW - 3 * HOUR)
    path = tmp_path / "influx-backfill.json"

    assert run(client, CONFIG, path, now=lambda: NOW, pause=0) == ["1m", "5m", "1h", "30m"]

    order = [bucket for bucket, _start, _stop in client.queries]
    assert order == sorted(order, key=["ems_1m", "ems_5m", "ems_1h", "ems_30m"].index)
    first = -(-(NOW - 3 * HOUR) // 60) * 60
    last = -(-NOW // 60) * 60
    assert pieces(client, "ems_1m") == [(first, first + HOUR), (first + HOUR, first + 2 * HOUR), (first + 2 * HOUR, last)]
    assert pieces(client, "ems_5m") == [(-(-(NOW - 3 * HOUR) // 300) * 300, -(-NOW // 300) * 300)]
    assert pieces(client, "ems_1h") == [(-(-(NOW - 3 * HOUR) // HOUR) * HOUR, -(-NOW // HOUR) * HOUR)]
    assert pieces(client, "ems_30m") == [(-(-(NOW - 3 * HOUR) // 1800) * 1800, -(-NOW // 1800) * 1800)]
    for bucket, start, stop in client.queries:
        window = {"ems_1m": 60, "ems_5m": 300, "ems_1h": HOUR, "ems_30m": 1800}[bucket]
        assert start % window == 0 and stop % window == 0
    assert len(client.queries) == 3 * (3 + 1 + 1) + 1

    client.queries.clear()
    assert run(client, CONFIG, path, now=lambda: NOW + HOUR, pause=0) == []
    assert client.queries == []


def test_raw_data_older_than_the_raw_retention_is_not_read(tmp_path):
    """The chain's steps stop at the raw retention; the forecast's half-hour step reads its own source."""

    client = Recording(oldest=NOW - 60 * 86400)

    run(client, CONFIG, tmp_path / "influx-backfill.json", now=lambda: NOW, pause=0)

    assert min(start for bucket, start, _stop in client.queries if bucket != "ems_30m") >= NOW - 14 * 86400


def test_buckets_that_keep_everything_still_give_the_half_hour_step_a_bounded_span(tmp_path):
    client = Recording(oldest=NOW - 400 * 86400)
    config = normalize_influxdb_config(
        {"enabled": True, "bucket_prefix": "ems", "retention": {"five_minute_days": 0, "thirty_minute_days": 0}}
    )

    assert run(client, config, tmp_path / "influx-backfill.json", now=lambda: NOW, pause=0) == ["1m", "5m", "1h", "30m"]
    assert min(start for bucket, start, _stop in client.queries if bucket == "ems_30m") == -(-(NOW - 400 * 86400) // 1800) * 1800


def test_three_months_of_raw_data_are_recomputed_when_the_raw_bucket_keeps_them(tmp_path):
    client = Recording(oldest=NOW - 60 * 86400)
    config = normalize_influxdb_config({"enabled": True, "bucket_prefix": "ems", "retention": {"raw_days": 92}})

    run(client, config, tmp_path / "influx-backfill.json", now=lambda: NOW, pause=0)

    assert min(start for bucket, start, _stop in client.queries if bucket == "ems_1m") == -(-(NOW - 60 * 86400) // 60) * 60


def test_a_piece_is_an_hour_or_sixty_windows_and_always_whole_windows():
    assert backfill._piece({"window": "1m"}) == HOUR
    assert backfill._piece({"window": "5m"}) == 5 * HOUR
    assert backfill._piece({"window": "1h"}) == 60 * HOUR
    assert backfill._piece({"window": "7s"}) % 7 == 0
    assert backfill._piece({"window": "7s"}) >= HOUR


def test_an_empty_raw_bucket_has_nothing_to_recompute(tmp_path):
    client = Recording(oldest=None)
    path = tmp_path / "influx-backfill.json"

    assert run(client, CONFIG, path, now=lambda: NOW, pause=0) == []
    assert client.queries == []
    assert backfill.load(path)["done"] == steps()


def test_a_stop_between_pieces_keeps_what_is_done_and_the_next_run_goes_on_from_there(tmp_path):
    client = Recording(oldest=NOW - 3 * HOUR)
    path = tmp_path / "influx-backfill.json"
    stop = threading.Event()
    stop.set()

    assert run(client, CONFIG, path, now=lambda: NOW, stop=stop, pause=0) == []
    assert len(client.queries) == 3
    done_first = list(client.queries)

    assert run(client, CONFIG, path, now=lambda: NOW + HOUR, pause=0) == ["1m", "5m", "1h", "30m"]
    again = client.queries[3:]
    assert not set(done_first) & set(again)
    assert pieces(client, "ems_1m")[-1][1] == -(-NOW // 60) * 60


def test_a_failed_query_raises_and_the_next_run_repeats_only_that_piece(tmp_path):
    client = Recording(oldest=NOW - 3 * HOUR, fail_at=4)
    path = tmp_path / "influx-backfill.json"

    with pytest.raises(ConnectionError):
        run(client, CONFIG, path, now=lambda: NOW, pause=0)
    assert len(client.queries) == 4

    run(client, CONFIG, path, now=lambda: NOW, pause=0)
    assert client.queries.count(client.queries[3]) == 1 + 3
    assert len(client.queries) == 3 * 5 + 1 + 1


def test_a_step_whose_flux_changed_is_recomputed_with_the_steps_that_read_it_and_not_before_it(tmp_path):
    path = tmp_path / "influx-backfill.json"
    run(Recording(), CONFIG, path, now=lambda: NOW, pause=0)
    record = backfill.load(path)
    record["done"]["5m"] = "an earlier flux"
    backfill._save(path, record)
    client = Recording()

    assert run(client, CONFIG, path, now=lambda: NOW, pause=0) == ["5m", "1h", "30m"]
    assert {bucket for bucket, _start, _stop in client.queries} == {"ems_5m", "ems_1h", "ems_30m"}


def test_a_step_whose_task_the_sync_brought_up_to_date_is_recomputed_although_its_flux_is_the_same(tmp_path):
    path = tmp_path / "influx-backfill.json"
    run(Recording(), CONFIG, path, now=lambda: NOW, pause=0)
    client = Recording()

    assert run(client, CONFIG, path, changed={"ems-downsample-5m:battery"}, now=lambda: NOW, pause=0) == ["5m", "1h", "30m"]
    assert run(client, CONFIG, path, changed={"ems-other-task"}, now=lambda: NOW, pause=0) == []


def test_a_resumed_step_starts_no_earlier_than_the_buckets_still_keep(tmp_path):
    path = tmp_path / "influx-backfill.json"
    wanted = steps()["1m"]
    backfill._save(path, {"version": 1, "target": backfill.target_of(CONFIG), "done": {}, "running": {"step": "1m", "fingerprint": wanted, "start": NOW - 40 * 86400, "next": NOW - 30 * 86400, "stop": NOW}})
    client = Recording(oldest=NOW - 40 * 86400)

    run(client, CONFIG, path, now=lambda: NOW, pause=0)

    assert min(start for bucket, start, _stop in client.queries if bucket == "ems_1m") >= NOW - 14 * 86400


def test_a_resumed_step_stops_at_now_even_when_it_was_planned_with_a_clock_ahead(tmp_path):
    path = tmp_path / "influx-backfill.json"
    wanted = steps()["1m"]
    backfill._save(path, {"version": 1, "target": backfill.target_of(CONFIG), "done": {}, "running": {"step": "1m", "fingerprint": wanted, "start": NOW - 2 * HOUR, "next": NOW - 2 * HOUR, "stop": NOW + 30 * 86400}})
    client = Recording(oldest=NOW - 2 * HOUR)

    run(client, CONFIG, path, now=lambda: NOW, pause=0)

    assert max(stop for bucket, _start, stop in client.queries if bucket == "ems_1m") == -(-NOW // 60) * 60


@pytest.mark.parametrize(
    "record",
    [
        {"version": 1, "done": []},
        {"version": 1, "done": {"1m": 5}},
        {"version": 1, "done": {}, "running": {"step": "1m", "fingerprint": "x", "start": 0, "stop": 10}},
        {"version": 1, "done": {}, "running": {"step": "1m", "fingerprint": "x", "start": 0, "next": 20, "stop": 10}},
        {"version": 1, "done": {}, "running": []},
        {"version": 1, "done": {}, "running": {"step": "1m", "fingerprint": "x", "start": 0, "next": 0, "stop": float("inf")}},
    ],
    ids=["done-a-list", "done-not-a-flux", "running-without-progress", "running-past-its-end", "running-a-list", "running-without-end"],
)
def test_a_record_of_the_wrong_shape_is_read_as_far_as_it_holds_and_recomputes_the_rest(tmp_path, record):
    path = tmp_path / "influx-backfill.json"
    record["target"] = backfill.target_of(CONFIG)
    path.write_text(__import__("json").dumps(record), encoding="utf-8")

    assert run(Recording(), CONFIG, path, now=lambda: NOW, pause=0) == ["1m", "5m", "1h", "30m"]


def test_a_step_with_a_task_switched_off_waits_with_the_steps_that_read_it(tmp_path):
    path = tmp_path / "influx-backfill.json"
    client = Recording()

    assert run(client, CONFIG, path, kept={"ems-downsample-5m:cells"}, now=lambda: NOW, pause=0) == ["1m"]
    assert set(backfill.load(path)["done"]) == {"1m"}

    assert run(client, CONFIG, path, now=lambda: NOW, pause=0) == ["5m", "1h", "30m"]


def test_another_influxdb_is_recomputed_on_its_own(tmp_path):
    path = tmp_path / "influx-backfill.json"
    run(Recording(), CONFIG, path, now=lambda: NOW, pause=0)
    other = normalize_influxdb_config({"enabled": True, "bucket_prefix": "ems", "url": "http://influx.example:8086"})
    client = Recording()

    assert run(client, other, path, now=lambda: NOW, pause=0) == ["1m", "5m", "1h", "30m"]


def test_the_real_client_asks_for_the_first_point_with_its_own_timeout_and_reads_its_time():
    from ems.history.influx_client import HistoryInfluxClient

    session = _Session(",result,table,_time\r\n,_result,0,2026-11-26T21:00:05.123456789Z\r\n")
    client = HistoryInfluxClient("http://influxdb:8086", "ems", "t", session=session, timeout=15)

    assert client.oldest_point_time("ems_raw", 86400, timeout=120) == epoch_seconds("2026-11-26T21:00:05Z")
    assert "|> range(start: -86400s)" in session.queries[0]
    assert "|> first()" in session.queries[0] and 'sort(columns: ["_time"])' in session.queries[0]
    assert "desc: true" not in session.queries[0]
    assert session.timeouts == [120]
    assert HistoryInfluxClient("http://influxdb:8086", "ems", "t", session=_Session("\r\n")).oldest_point_time("ems_raw", 60) is None


def test_the_real_client_runs_a_piece_with_its_timeout_and_raises_what_influxdb_refuses():
    from ems.history.influx_client import HistoryInfluxClient

    session = _Session("", status=400)
    client = HistoryInfluxClient("http://influxdb:8086", "ems", "t", session=session)

    with pytest.raises(RuntimeError):
        client.run_flux("from(bucket: \"ems_raw\")", timeout=120)
    assert session.queries == ['from(bucket: "ems_raw")']
    assert session.timeouts == [120]


class _Session:
    def __init__(self, text, status=200):
        self.text = text
        self.status = status
        self.queries = []
        self.timeouts = []

    def post(self, url, **kwargs):
        self.queries.append(kwargs["json"]["query"])
        self.timeouts.append(kwargs["timeout"])

        def raise_for_status():
            if self.status >= 400:
                raise RuntimeError(f"HTTP {self.status}")

        return SimpleNamespace(text=self.text, raise_for_status=raise_for_status)


def test_influxdb_times_with_nanoseconds_are_read_to_the_second():
    assert epoch_seconds("2026-11-28T03:20:34.123456789Z") == 1_795_836_034
    assert epoch_seconds("2026-11-28T03:20:34Z") == 1_795_836_034


def test_the_keeper_recomputes_after_its_round_and_a_failure_does_not_fail_the_round(tmp_path, caplog):
    client = Recording(oldest=None)
    client.buckets["ems_raw"] = 0
    path = tmp_path / "influx-backfill.json"
    keeper = InfluxSchemaKeeper(CONFIG, client_factory=lambda: client, lock=lambda timeout: _nothing(), backfill_path=path, backfill_pause=0)

    assert keeper.reconcile() == RECHECK_SECONDS
    assert backfill.load(path)["done"] == steps()

    path.unlink()
    client.oldest = NOW - 3 * HOUR
    client.fail_at = 0
    with caplog.at_level(logging.INFO):
        assert keeper.reconcile() == RECHECK_SECONDS
    assert "event=influx_backfill_failed" in caplog.text
    assert "event=influx_schema_unreachable" not in caplog.text


def _keeper(client, path):
    return InfluxSchemaKeeper(CONFIG, client_factory=lambda: client, lock=lambda timeout: _nothing(), backfill_path=path, backfill_pause=0)


def test_the_keeper_lets_a_step_with_a_task_switched_off_wait(tmp_path):
    client = Recording()
    client.buckets["ems_raw"] = 0
    schema.sync(client, CONFIG)
    next(task for task in client.tasks.values() if task["name"] == "ems-downsample-5m:cells")["status"] = "inactive"
    path = tmp_path / "influx-backfill.json"

    _keeper(client, path).reconcile()

    assert set(backfill.load(path)["done"]) == {"1m"}
    assert {bucket for bucket, _start, _stop in client.queries} == {"ems_1m"}


def test_the_keeper_recomputes_a_step_whose_task_its_sync_brought_up_to_date(tmp_path):
    client = Recording()
    client.buckets["ems_raw"] = 0
    path = tmp_path / "influx-backfill.json"
    keeper = _keeper(client, path)
    keeper.reconcile()
    client.queries.clear()
    task = next(task for task in client.tasks.values() if task["name"] == "ems-downsample-1h")
    task["flux"] = task["flux"].replace("mean", "last", 1)

    keeper.reconcile()

    assert {bucket for bucket, _start, _stop in client.queries} == {"ems_1h"}


def test_a_keeper_told_to_stop_ends_its_recomputation_after_the_piece_it_is_on(tmp_path):
    client = Recording()
    client.buckets["ems_raw"] = 0
    path = tmp_path / "influx-backfill.json"
    keeper = _keeper(client, path)
    keeper._stop.set()

    keeper.reconcile()

    assert len(client.queries) == 3
    assert backfill.load(path)["running"]["step"] == "1m"


def test_the_ems_keeps_its_record_in_its_data_directory(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(InfluxSchemaKeeper, "start", lambda self: started.append(self))
    monkeypatch.setattr(backfill, "resolve_data_dir", lambda data_dir=None: tmp_path)

    keeper = start_schema_keeper(CONFIG)

    assert started == [keeper]
    assert keeper.backfill_path == tmp_path / "influx-backfill.json"


class _nothing:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_the_half_hour_step_reaches_back_as_far_as_the_five_minute_bucket_keeps(tmp_path):
    """The forecast's step is new; its source holds a year, the raw bucket only two weeks."""

    class FromFiveMinutes(Recording):
        def oldest_point_time(self, bucket_name, seconds_back, timeout=None):
            self.asked = getattr(self, "asked", []) + [(bucket_name, seconds_back)]
            return NOW - 300 * 86400 if bucket_name == "ems_5m" else NOW - 3 * HOUR

    client = FromFiveMinutes()

    assert "30m" in run(client, CONFIG, tmp_path / "influx-backfill.json", now=lambda: NOW, pause=0)

    assert ("ems_5m", 365 * 86400) in client.asked
    first = min(start for bucket, start, _stop in client.queries if bucket == "ems_30m")
    assert first == -(-(NOW - 300 * 86400) // 1800) * 1800
    assert min(start for bucket, start, _stop in client.queries if bucket == "ems_1m") >= NOW - 14 * 86400

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The forecast store's reads against a real InfluxDB, with the field types the EMS writes.

The unit tests answer the store with canned CSV, so a query InfluxDB itself
refuses passed them: ``available`` and ``surplus_export`` are written as
booleans beside float fields, and a pivot over both stopped every PV fit of
the first real installation with ``schema collision``. This runs the store's
device reads against the InfluxDB image the bundled setup pins.
"""

import re
import socket
import subprocess
import time
import uuid
from pathlib import Path

import pytest
import requests

from docker_e2e_utils import docker_compose_ready
from ems.forecast.store import ForecastStore
from ems.forecast.weather import Sample
from scripts.influx_utils import InfluxHTTPClient

pytestmark = [
    pytest.mark.integration,
    pytest.mark.docker,
    pytest.mark.skipif(not docker_compose_ready(), reason="Docker is not available"),
]

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "forecast-store-test-token"
SLOT = 1800


def _pinned_image():
    compose = (ROOT / "deploy" / "docker" / "compose.influxdb.yml").read_text(encoding="utf-8")
    return re.search(r"image:\s*(influxdb:\S+)", compose).group(1)


def _free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture(scope="module")
def influx():
    name = f"ems-forecast-store-{uuid.uuid4().hex[:8]}"
    port = _free_port()
    subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", name, "-p", f"127.0.0.1:{port}:8086",
            "-e", "DOCKER_INFLUXDB_INIT_MODE=setup",
            "-e", "DOCKER_INFLUXDB_INIT_USERNAME=ems",
            "-e", "DOCKER_INFLUXDB_INIT_PASSWORD=forecast-store-test",
            "-e", "DOCKER_INFLUXDB_INIT_ORG=ems",
            "-e", "DOCKER_INFLUXDB_INIT_BUCKET=ems_30m",
            "-e", f"DOCKER_INFLUXDB_INIT_ADMIN_TOKEN={TOKEN}",
            _pinned_image(),
        ],
        check=True, capture_output=True, timeout=120,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 90
        client = InfluxHTTPClient(url, "ems", TOKEN)
        while True:
            try:
                client.query_csv('buckets() |> limit(n: 1)')
                break
            except requests.RequestException:
                if time.monotonic() > deadline:
                    raise
                time.sleep(1)
        yield client
    finally:
        subprocess.run(["docker", "rm", "-f", "-v", name], capture_output=True, timeout=60)


def test_a_device_s_half_hours_read_with_its_boolean_fields_as_numbers(influx):
    stamp = (int(time.time()) // SLOT - 4) * SLOT
    influx.write_lines(
        "ems_30m",
        [
            f"zendure_device,device=a solar=120,solar1=80,solar2=40,soc=55,pack_out=0,output=100,available=true,surplus_export=false {stamp}000000000",
            f"zendure_device,device=a solar=0,soc=54,output=0,available=false,surplus_export=true {stamp + SLOT}000000000",
        ],
    )

    slots = ForecastStore(influx, {"bucket_prefix": "ems"}).device_slots(stamp - 2 * SLOT, stamp + 2 * SLOT)

    assert [(slot.device, slot.available, slot.surplus_export, slot.soc) for slot in slots] == [
        ("a", 1.0, 0.0, 55.0),
        ("a", 0.0, 1.0, 54.0),
    ]
    assert slots[0].solar["solar1"] == 80.0


def test_the_energy_so_far_splits_the_grid_meter_and_keeps_the_house_s_share_of_the_import(influx):
    influx.ensure_bucket("ems_1m")
    start = (int(time.time()) // 3600 - 3) * 3600
    lines = []
    for minute in range(61):
        stamp = start + minute * 60
        grid = 600.0 if minute < 30 else -300.0
        lines.append(f"shelly_meter grid_power={grid},house_load=400 {stamp}000000000")
        lines.append(f"zendure_device,device=a solar=200 {stamp}000000000")
    influx.write_lines("ems_1m", lines)

    so_far = ForecastStore(influx, {"bucket_prefix": "ems"}).energy_since(start, start + 3600)

    assert so_far["load_kwh"] == pytest.approx(0.4, abs=0.01)
    assert so_far["pv_kwh"] == pytest.approx(0.2, abs=0.01)
    assert so_far["import_kwh"] == pytest.approx(0.3, abs=0.01)
    assert so_far["export_kwh"] == pytest.approx(0.15, abs=0.01)
    assert so_far["house_import_kwh"] == pytest.approx(0.2, abs=0.01)


def test_each_hour_holds_the_mean_power_of_every_device_and_the_house(influx):
    influx.ensure_bucket("ems_1m")
    start = (int(time.time()) // 3600 - 5) * 3600
    lines = []
    for minute in range(120):
        stamp = start + minute * 60
        lines.append(f"zendure_device,device=a solar={200.0 if minute < 60 else 100.0} {stamp}000000000")
        lines.append(f"zendure_device,device=b solar=100 {stamp}000000000")
        lines.append(f"shelly_meter house_load=400,grid_power=50 {stamp}000000000")
    influx.write_lines("ems_1m", lines)

    hours = ForecastStore(influx, {"bucket_prefix": "ems"}).hourly_energy(start, start + 7200)

    assert sorted(hours) == [start, start + 3600]
    assert hours[start]["pv"] == pytest.approx(0.3) and hours[start + 3600]["pv"] == pytest.approx(0.2)
    assert hours[start]["load"] == pytest.approx(0.4) and hours[start + 3600]["load"] == pytest.approx(0.4)


def test_the_kept_curve_is_read_for_the_forecast_it_was_kept_for(influx):
    influx.ensure_bucket("ems_forecast")
    start = (int(time.time()) // 900 - 40) * 900
    influx.write_lines(
        "ems_forecast",
        [
            f"forecast_curve,issued=dayahead pv_p10=100,pv_p50=200,pv_p90=300,load_p50=400,pv_learned=0.5 {start}000000000",
            f"forecast_curve,issued=dayahead pv_p50=250,load_p50=410 {start + 900}000000000",
            f"forecast_curve,issued=intraday pv_p50=999,load_p50=999 {start}000000000",
        ],
    )

    curve = ForecastStore(influx, {"bucket_prefix": "ems"}).issued_curve(start, start + 1800, "dayahead")

    assert curve == {
        start: {"pv_w": 200.0, "load_w": 400.0, "pv_learned": 0.5},
        start + 900: {"pv_w": 250.0, "load_w": 410.0, "pv_learned": None},
    }


def test_a_morning_forecast_kept_late_is_left_out_of_what_the_ranges_learn(influx):
    influx.ensure_bucket("ems_forecast")
    store = ForecastStore(influx, {"bucket_prefix": "ems"})
    day = (int(time.time()) // 86400 - 20) * 86400
    store.write_accuracy("2020-02-01", day, "intraday", "clear", 4.0, 5.0, place="p", late_capture=False)
    store.write_accuracy("2020-02-02", day + 86400, "intraday", "clear", 6.0, 6.1, place="p", late_capture=True)
    store.write_accuracy("2020-02-03", day + 2 * 86400, "intraday", "mixed", 3.0, 2.0, place="p")

    assert store.accuracy(30 * 86400, "p", issued="intraday") == [("clear", 4.0, 5.0), ("mixed", 3.0, 2.0)]


def test_the_days_scored_without_a_live_score_are_named_with_their_left_out_mark(influx):
    influx.ensure_bucket("live_forecast")
    store = ForecastStore(influx, {"bucket_prefix": "live"})
    day = (int(time.time()) // 86400 - 3) * 86400
    store.write_accuracy("2020-01-01", day, "dayahead", "clear", 4.0, 5.0)
    store.write_accuracy("2020-01-02", day + 86400, "dayahead", "clear", 4.0, 5.0)
    store.write_accuracy("2020-01-02", day + 86400, "latest", "clear", 4.5, 5.0)
    store.write_accuracy("2020-01-03", day + 2 * 86400, "dayahead", "clear", 4.0, 0.2, excluded=True)
    store.write_accuracy("2020-01-03", day + 2 * 86400, "dayahead", "clear", 8.0, 7.0, kind="load")
    store.write_accuracy("2020-01-04", day + 3 * 86400, "dayahead", "clear", 4.0, 5.0, hourly=(1.0, 5.0))
    store.write_unscored("2020-01-04", day + 3 * 86400, "latest", kind="pv")

    assert store.accuracy_days_without_issued(7 * 86400, "latest") == {"2020-01-01": False, "2020-01-03": True}
    assert "2020-01-04" not in store.accuracy_days_without_hours(7 * 86400)


def test_the_days_scored_before_their_hours_are_named(influx):
    influx.ensure_bucket("ems_forecast")
    store = ForecastStore(influx, {"bucket_prefix": "ems"})
    day = (int(time.time()) // 86400 - 3) * 86400
    store.write_accuracy("2020-01-01", day, "dayahead", "clear", 4.0, 5.0)
    store.write_accuracy("2020-01-02", day + 86400, "dayahead", "clear", 4.0, 5.0, hourly=(1.0, 5.0))
    store.write_accuracy("2020-01-02", day + 86400, "dayahead", "clear", 8.0, 7.0, kind="load", hourly=(0.0, 0.0))

    store.write_accuracy("2020-01-03", day + 2 * 86400, "dayahead", "clear", 4.0, 0.2, excluded=True)
    store.write_accuracy("2020-01-03", day + 2 * 86400, "dayahead", "clear", 8.0, 7.0, kind="load")

    assert store.accuracy_days_without_hours(7 * 86400) == {"2020-01-01": False, "2020-01-03": True}


def test_the_hours_of_air_temperature_are_counted_per_utc_day_as_influxdb_holds_them(influx):
    influx.ensure_bucket("ems_forecast")
    day = (int(time.time()) // 86400 - 3) * 86400
    store = ForecastStore(influx, {"bucket_prefix": "ems"})
    hours = [Sample(start=day + hour * 3600, seconds=3600, temperature=10.0 + hour) for hour in range(24)]
    hours += [Sample(start=day + 86400 + hour * 3600, seconds=3600, temperature=5.0) for hour in range(7)]
    store.write_weather("weather_temperature", hours, {"source": "historical_forecast", "place": "52.52_13.38"})
    store.write_weather("weather_temperature", hours[:3], {"source": "historical_forecast", "place": "elsewhere"})

    days = store.temperature_days(day, day + 3 * 86400, "52.52_13.38")
    back = store.weather("weather_temperature", day, day + 86400, {"place": "52.52_13.38"})

    assert days == {day: 24, day + 86400: 7}
    assert [sample.temperature for sample in back[:3]] == [10.0, 11.0, 12.0]

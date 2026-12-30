# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The past year as the forecast keeps it: efficiencies, held-back PV and grid energy.

The efficiencies come from five-minute windows sorted by what a device did,
a straight line through output and input per path; held-back PV is the PV
model's power minus what a device gave, only in the half-hours the model
already calls held back; the store keeps both in the forecast bucket.
"""

import calendar
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from ems.forecast import battery, efficiency, pv_model, unused
from ems.forecast.pv_model import DeviceSlot
from ems.forecast.store import ForecastStore

pytestmark = pytest.mark.unit

BERLIN = ZoneInfo("Europe/Berlin")
DAY = 86400
HALF = 1800


def _utc(*parts):
    return calendar.timegm((*parts, 0, 0)[:6])


def _day_of(epoch):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).astimezone(BERLIN).strftime("%Y-%m-%d")


def _month_of(epoch):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).astimezone(BERLIN).strftime("%Y-%m")


def _direct(start, out, slope=1.05, loss=18.0, device="d"):
    return efficiency.Window(start=start, device=device, solar=slope * out + loss, output=out, grid_input=0.0, flow=0.0)


def _discharge(start, out, slope=1.04, loss=17.0, device="d"):
    return efficiency.Window(start=start, device=device, solar=0.0, output=out, grid_input=0.0, flow=-(slope * out + loss))


# --- efficiency -------------------------------------------------------------


@pytest.mark.parametrize(
    ("window", "path"),
    [
        (efficiency.Window(0, "d", solar=400.0, output=350.0, grid_input=0.0, flow=2.0), "direct"),
        (efficiency.Window(0, "d", solar=0.0, output=200.0, grid_input=0.0, flow=-230.0), "discharge"),
        (efficiency.Window(0, "d", solar=300.0, output=0.0, grid_input=0.0, flow=285.0), "pv_charge"),
        (efficiency.Window(0, "d", solar=0.0, output=0.0, grid_input=800.0, flow=760.0), "ac_charge"),
        (efficiency.Window(0, "d", solar=0.0, output=50.0, grid_input=800.0, flow=700.0), None),
        (efficiency.Window(0, "d", solar=0.0, output=0.0, grid_input=0.0, flow=-4.0), "idle"),
        (efficiency.Window(0, "d", solar=400.0, output=200.0, grid_input=0.0, flow=150.0), None),
        (efficiency.Window(0, "d", solar=0.0, output=300.0, grid_input=0.0, flow=-100.0), None),
    ],
)
def test_a_window_is_sorted_by_what_the_device_did_and_an_impossible_ratio_is_left_out(window, path):
    sorted_as = efficiency.classify(window)

    assert (sorted_as[0] if sorted_as else None) == path


def test_without_the_bms_only_the_direct_path_is_told_from_the_device_s_own_idle_battery():
    quiet = efficiency.Window(0, "d", solar=400.0, output=350.0, grid_input=0.0, flow=None, pack_in=0.0, pack_out=0.0)
    discharging = efficiency.Window(0, "d", solar=0.0, output=200.0, grid_input=0.0, flow=None, pack_in=200.0, pack_out=0.0)

    assert efficiency.classify(quiet)[0] == "direct"
    assert efficiency.classify(discharging) is None


def test_a_line_through_output_and_input_gives_the_best_efficiency_and_the_loss_while_running():
    windows = [_direct(index * 300, 80.0 + 20.0 * index) for index in range(30)] + [_discharge(DAY + index * 300, 60.0 + 15.0 * index) for index in range(30)]

    summary = efficiency.summarize(list(efficiency.day_stats(windows, lambda epoch: str(epoch - epoch % DAY)).values()))

    assert summary["direct"]["efficiency"] == pytest.approx(1 / 1.05, abs=1e-4)
    assert summary["direct"]["running_loss_w"] == pytest.approx(18.0, abs=0.05)
    assert summary["direct"]["at_w"]["100"] == pytest.approx(100 / (1.05 * 100 + 18), abs=1e-4)
    assert summary["discharge"]["running_loss_w"] == pytest.approx(17.0, abs=0.05)
    assert summary["days"] == 2


def test_a_path_with_too_few_windows_says_nothing():
    windows = [_direct(index * 300, 100.0 + index) for index in range(efficiency.MIN_WINDOWS - 1)]

    summary = efficiency.summarize(list(efficiency.day_stats(windows, lambda epoch: "x").values()))

    assert summary["direct"] is None
    assert summary["battery_path"] is None


def test_a_day_s_sums_survive_the_bucket_and_add_up_to_a_period():
    windows = [_direct(index * 300, 100.0 + 10.0 * index) for index in range(30)]
    stats = efficiency.day_stats(windows, lambda epoch: "7")[("d", "7")]

    copied = efficiency.DayStats.from_fields("d", "7", stats.fields())

    assert copied == stats
    assert efficiency.summarize([copied, copied])["direct"]["windows"] == 60


def test_the_battery_s_round_trip_is_its_charge_times_its_discharge_at_the_power_it_usually_gave():
    windows = [_discharge(index * 300, 200.0) for index in range(15)] + [_discharge(5000 + index * 300, 400.0) for index in range(15)]
    windows += [efficiency.Window(DAY + index * 300, "d", solar=300.0, output=0.0, grid_input=0.0, flow=288.0) for index in range(30)]
    windows += [efficiency.Window(2 * DAY + index * 300, "d", solar=0.0, output=0.0, grid_input=0.0, flow=-3.0) for index in range(30)]

    summary = efficiency.summarize(list(efficiency.day_stats(windows, lambda epoch: str(epoch // DAY)).values()))
    measured = efficiency.measured_battery(summary)

    typical = 300.0 / (1.04 * 300.0 + 17.0)
    assert summary["discharge"]["typical"] == pytest.approx(typical, abs=1e-4)
    assert summary["battery_path"] == pytest.approx(0.96 * typical, abs=1e-4)
    assert summary["idle_w"] == pytest.approx(3.0)
    assert measured["pack"] == {"efficiency": round(0.96 / 1.04, 3), "running_loss_w": pytest.approx(17.0, abs=0.1), "standby_w": 0.0}
    assert measured["device"] is None


# --- held-back PV and grid energy --------------------------------------------


class _Model:
    latitude, longitude = 52.5, 13.4

    def __init__(self, watts, charge_ceilings=None):
        self.watts = watts
        self.charge_ceilings = charge_ceilings or {}

    def power(self, device, input_name, start, seconds, ghi, temperature=None):
        heat = 0.5 if temperature is not None and temperature >= 30 else 1.0
        return (self.watts * heat if ghi else None), "bin"


def test_a_half_hour_that_both_exported_and_imported_keeps_both():
    start = _utc(2026, 6, 1, 12, 0)
    samples = [(start + index * 300, watts, 300) for index, watts in enumerate([-600, -600, 300, 300, -120, 0])]

    grid = unused.grid_by_half_hour(samples)

    imported, exported, seconds = grid[start]
    assert imported == pytest.approx(50.0)
    assert exported == pytest.approx(110.0)
    assert seconds == HALF


def test_only_a_half_hour_the_model_calls_held_back_counts_and_only_above_the_noise():
    start = _utc(2026, 6, 1, 12, 0)
    grid = {start + index * HALF: (0.0, 100.0, HALF) for index in range(4)}
    slots = [
        DeviceSlot(start=start, device="d", solar={pv_model.TOTAL: 300.0}, soc=100.0, max_soc=100.0, output=120.0, pack_out=0.0),
        DeviceSlot(start=start + HALF, device="d", solar={pv_model.TOTAL: 300.0}, soc=60.0, max_soc=100.0, output=200.0, pack_out=100.0, grid_input=40.0),
        DeviceSlot(start=start + 2 * HALF, device="d", solar={pv_model.TOTAL: 580.0}, soc=100.0, max_soc=100.0),
        DeviceSlot(start=start + 3 * HALF, device="d", solar={pv_model.TOTAL: 300.0}, soc=100.0, max_soc=100.0, grid_reverse=1.0),
    ]
    irradiance = {slot.start: 700.0 for slot in slots}

    half_hours = unused.measured(slots, irradiance, _Model(600.0), grid)

    assert half_hours[start].unused_full_wh == pytest.approx((600.0 - 330.0) * 0.5)
    assert half_hours[start].output_wh == pytest.approx(60.0)
    assert half_hours[start + HALF].unused_full_wh == 0.0
    assert half_hours[start + HALF].charge_wh == pytest.approx(50.0)
    assert half_hours[start + HALF].ac_charge_wh == pytest.approx(20.0)
    assert half_hours[start + 2 * HALF].unused_full_wh == 0.0
    assert half_hours[start + 3 * HALF].unused_full_wh == 0.0
    assert half_hours[start + 3 * HALF].export_wh == 100.0


def test_a_battery_charging_at_its_limit_is_held_back_at_the_limit_not_for_being_full():
    start = _utc(2026, 6, 1, 12, 0)
    slots = [DeviceSlot(start=start + index * HALF, device="d", solar={pv_model.TOTAL: 300.0}, soc=50.0, max_soc=100.0, pack_out=1000.0) for index in range(20)]
    grid = {slot.start: (0.0, 0.0, HALF) for slot in slots}

    half_hours = unused.measured(slots, {slot.start: 700.0 for slot in slots}, _Model(600.0, {"d": 1000.0}), grid)

    assert half_hours[start].unused_limit_wh == pytest.approx((600.0 - 330.0) * 0.5)
    assert half_hours[start].unused_full_wh == 0.0


def test_a_week_of_small_charges_is_measured_against_the_limit_the_model_learned_not_against_itself():
    start = _utc(2026, 12, 1, 11, 0)
    slots = [DeviceSlot(start=start + index * HALF, device="d", solar={pv_model.TOTAL: 160.0}, soc=50.0, max_soc=100.0, pack_out=150.0) for index in range(30)]
    grid = {slot.start: (0.0, 0.0, HALF) for slot in slots}

    half_hours = unused.measured(slots, {slot.start: 300.0 for slot in slots}, _Model(400.0, {"d": 1000.0}), grid)

    assert all(half_hour.unused_limit_wh == 0.0 for half_hour in half_hours.values())


def test_a_half_hour_the_meter_covered_in_part_is_left_out():
    start = _utc(2026, 6, 1, 12, 0)

    half_hours = unused.measured([], {}, None, {start: (10.0, 0.0, 1200), start + HALF: (10.0, 0.0, 1500)})

    assert list(half_hours) == [start + HALF]


def test_what_a_full_battery_held_back_on_a_hot_half_hour_is_what_the_model_gives_at_that_temperature():
    start = _utc(2026, 6, 1, 12, 0)
    grid = {start: (0.0, 100.0, HALF), start + HALF: (0.0, 100.0, HALF)}
    slots = [
        DeviceSlot(start=start, device="d", solar={pv_model.TOTAL: 200.0}, soc=100.0, max_soc=100.0),
        DeviceSlot(start=start + HALF, device="d", solar={pv_model.TOTAL: 200.0}, soc=100.0, max_soc=100.0),
    ]

    half_hours = unused.measured(slots, {slot.start: 700.0 for slot in slots}, _Model(600.0), grid, temperatures={start: 32.0, start + HALF: 18.0})

    assert half_hours[start].unused_full_wh == pytest.approx((300.0 - 220.0) * 0.5)
    assert half_hours[start + HALF].unused_full_wh == pytest.approx((600.0 - 220.0) * 0.5)


def test_a_modelled_hot_half_hour_takes_the_model_at_its_temperature():
    noon = _utc(2026, 6, 1, 10, 0)
    store = battery.Battery(name="d", soc=20.0, capacity_kwh=1.0, min_soc=20.0, charge_limit_w=0.0)

    cool = unused.modelled([noon], _Model(1000.0), {noon: 800.0}, lambda start: 0.0, [store], ["d"], {noon: 15.0})
    hot = unused.modelled([noon], _Model(1000.0), {noon: 800.0}, lambda start: 0.0, [store], ["d"], {noon: 33.0})

    assert hot[noon].surplus_wh == pytest.approx(cool[noon].surplus_wh / 2)


def test_a_modelled_half_hour_runs_the_models_through_today_s_batteries_from_their_minimum():
    noon = _utc(2026, 6, 1, 10, 0)
    night = _utc(2026, 6, 1, 22, 0)
    store = battery.Battery(name="d", soc=80.0, capacity_kwh=1.0, min_soc=20.0, charge_limit_w=1000.0)

    half_hours = unused.modelled([noon, night, night + HALF], _Model(2000.0), {noon: 800.0, night: 0.0}, lambda start: 200.0, [store], ["d"])

    assert set(half_hours) == {noon, night, night + HALF}
    assert half_hours[noon].modelled and half_hours[noon].surplus_wh > 0
    assert half_hours[noon].charge_wh == pytest.approx(500.0)
    assert half_hours[night].import_wh == pytest.approx(0.0)


def test_a_modelled_night_without_irradiance_still_draws_on_the_battery():
    night = _utc(2026, 6, 1, 22, 0)
    model = pv_model.PvModel(latitude=52.5, longitude=13.4, kwp={"d": 1.0})
    store = battery.Battery(name="d", soc=20.0, capacity_kwh=1.0, min_soc=20.0)

    half_hours = unused.modelled([night], model, {}, lambda start: 300.0, [store], ["d"])

    assert half_hours[night].import_wh == pytest.approx(150.0)


def test_a_month_keeps_its_modelled_import_apart():
    start = _utc(2026, 1, 10, 0, 0)
    rows = [
        unused.HalfHour(start=start, import_wh=200.0),
        unused.HalfHour(start=start + HALF, import_wh=300.0, surplus_wh=50.0, modelled=True),
    ]

    months = unused.month_totals(rows, _month_of)

    assert months["2026-01"]["import_kwh"] == pytest.approx(0.5)
    assert months["2026-01"]["import_modelled_kwh"] == pytest.approx(0.3)
    assert "import_wh" not in months["2026-01"]
    assert (months["2026-01"]["half_hours"], months["2026-01"]["modelled"]) == (2, 1)


# --- the store -------------------------------------------------------------------


class _Client:
    def __init__(self, answers=None):
        self.answers = list(answers or [])
        self.queries = []
        self.lines = []

    def query_csv(self, flux):
        self.queries.append(flux)
        return self.answers.pop(0) if self.answers else ""

    def write_lines(self, bucket, lines):
        self.lines.extend((bucket, line) for line in lines)


def test_the_meter_s_five_minute_means_are_keyed_by_their_start():
    client = _Client([",result,table,_time,_value\n,_result,0,2026-06-01T12:05:00Z,-250\n"])

    samples = ForecastStore(client, {"bucket_prefix": "ems"}).grid_samples(_utc(2026, 6, 1, 12, 0), _utc(2026, 6, 1, 12, 30))

    assert samples == [(_utc(2026, 6, 1, 12, 0), -250.0, 300)]
    assert 'from(bucket: "ems_5m")' in client.queries[0] and '"grid_power"' in client.queries[0]


def test_a_device_s_window_carries_its_packs_measured_power_summed():
    packs = ",result,table,device,_time,_value\n,_result,0,east,2026-06-01T22:05:00Z,-210.5\n"
    devices = ",result,table,_time,device,solar,output,grid_input,pack_in,pack_out\n,_result,0,2026-06-01T22:05:00Z,east,0,200,0,200,0\n,_result,0,2026-06-01T22:10:00Z,east,0,190,0,190,0\n"
    client = _Client([packs, devices])

    windows = ForecastStore(client, {"bucket_prefix": "ems"}).efficiency_windows(_utc(2026, 6, 1, 22, 0), _utc(2026, 6, 1, 22, 10))

    assert [(window.start, window.flow, window.pack_in) for window in windows] == [(_utc(2026, 6, 1, 22, 0), -210.5, 200.0), (_utc(2026, 6, 1, 22, 5), None, 190.0)]
    assert '"battery_pack"' in client.queries[0] and "sum()" in client.queries[0]


def test_flows_are_written_by_source_and_a_measured_half_hour_wins_over_a_modelled_one():
    client = _Client()
    store = ForecastStore(client, {"bucket_prefix": "ems"})
    store.write_flows([unused.HalfHour(start=_utc(2026, 6, 1, 12, 0), export_wh=12.5), unused.HalfHour(start=_utc(2026, 6, 2, 12, 0), surplus_wh=3.0, modelled=True)])

    assert [bucket for bucket, _line in client.lines] == ["ems_forecast", "ems_forecast"]
    assert client.lines[0][1].startswith("forecast_flow,source=measured ") and "export_wh=12.5" in client.lines[0][1]
    assert client.lines[1][1].startswith("forecast_flow,source=modelled ")

    answer = (
        ",result,table,_time,source,export_wh,surplus_wh\n"
        ",_result,0,2026-06-01T12:00:00Z,measured,12.5,0\n"
        ",_result,1,2026-06-01T12:00:00Z,modelled,0,9\n"
        ",_result,1,2026-06-02T12:00:00Z,modelled,0,3\n"
    )
    flows = ForecastStore(_Client([answer]), {"bucket_prefix": "ems"}).flows(0, _utc(2027, 1, 1, 0, 0))
    assert [(item.start, item.modelled, item.export_wh, item.surplus_wh) for item in flows] == [
        (_utc(2026, 6, 1, 12, 0), False, 12.5, 0.0),
        (_utc(2026, 6, 2, 12, 0), True, 0.0, 3.0),
    ]


def test_a_device_s_day_of_sums_goes_to_the_forecast_bucket_at_its_local_midnight():
    client = _Client()
    stats = efficiency.DayStats(device="east", day=str(_utc(2026, 5, 31, 22, 0)))
    stats.idle_n, stats.idle_sum = 3, 9.0

    ForecastStore(client, {"bucket_prefix": "ems"}).write_efficiency([stats], int)

    line = client.lines[0][1]
    assert line.startswith("forecast_efficiency,device=east ") and "idle_sum=9" in line
    assert line.endswith(str(_utc(2026, 5, 31, 22, 0) * 1_000_000_000))


def test_the_charge_ceilings_the_model_learned_are_kept_with_it():
    import json

    model = pv_model.PvModel(latitude=52.5, longitude=13.4, fitted_at=_utc(2026, 6, 1, 2, 0), charge_ceilings={"east": 980.0})
    client = _Client()
    ForecastStore(client, {"bucket_prefix": "ems"}).write_model(model)
    meta_line = [line for _bucket, line in client.lines if line.startswith("forecast_meta")][0]
    assert "charge_ceilings" in meta_line and "980" in meta_line

    meta = json.dumps({"latitude": 52.5, "longitude": 13.4, "charge_ceilings": {"east": 980.0, "broken": "x"}})
    answer = ",result,table,_time,fitted_at,model\n,_result,0,2026-06-01T02:00:00Z," + str(_utc(2026, 6, 1, 2, 0)) + ',"' + meta.replace('"', '""') + '"\n'
    read = ForecastStore(_Client([answer, ""]), {"bucket_prefix": "ems"}).read_model()

    assert read.charge_ceilings == {"east": 980.0}


def test_the_skies_a_model_learned_under_each_month_are_kept_with_it():
    import json

    model = pv_model.PvModel(latitude=52.5, longitude=13.4, fitted_at=_utc(2026, 6, 1, 2, 0), sky_shares={6: {"clear": 0.4, "mixed": 0.3, "overcast": 0.2}})
    client = _Client()
    ForecastStore(client, {"bucket_prefix": "ems"}).write_model(model)
    meta_line = [line for _bucket, line in client.lines if line.startswith("forecast_meta")][0]
    assert "sky_shares" in meta_line

    meta = json.dumps({"latitude": 52.5, "longitude": 13.4, "sky_shares": {"6": {"clear": 0.4, "mixed": 0.3, "overcast": 0.2}}})
    answer = ",result,table,_time,fitted_at,model\n,_result,0,2026-06-01T02:00:00Z," + str(_utc(2026, 6, 1, 2, 0)) + ',"' + meta.replace('"', '""') + '"\n'
    read = ForecastStore(_Client([answer, ""]), {"bucket_prefix": "ems"}).read_model()

    assert read.sky_shares == {6: {"clear": 0.4, "mixed": 0.3, "overcast": 0.2}}


def test_a_curve_step_keeps_how_much_of_it_the_model_had_learned_and_reads_it_back():
    start = _utc(2026, 6, 14, 10, 0)
    snapshot = {
        "issued_at": start,
        "curve": {"times": [start, start + 900], "pv_w": {"p50": [800.0, 0.0]}, "pv_learned": [0.5, None]},
        "days": [],
    }
    client = _Client()
    ForecastStore(client, {"bucket_prefix": "ems"}).write_snapshot(snapshot, "dayahead")
    lines = [line for _bucket, line in client.lines if line.startswith("forecast_curve")]
    assert "pv_learned=0.5" in lines[0]
    assert "pv_learned" not in lines[1]

    answer = ",result,table,_time,pv_p50,load_p50,pv_learned\n,_result,0,2026-06-14T10:00:00Z,800,400,0.5\n,_result,0,2026-06-14T10:15:00Z,0,400,\n"
    curve = ForecastStore(_Client([answer]), {"bucket_prefix": "ems"}).issued_curve(start, start + 1800, "dayahead")

    assert curve == {start: {"pv_w": 800.0, "load_w": 400.0, "pv_learned": 0.5}, start + 900: {"pv_w": 0.0, "load_w": 400.0, "pv_learned": None}}


def test_a_scored_day_keeps_its_learned_share_and_one_without_writes_none():
    client = _Client()
    store = ForecastStore(client, {"bucket_prefix": "ems"})
    store.write_accuracy("2026-06-14", _utc(2026, 6, 13, 22, 0), "latest", "clear", 10.0, 11.0, learned=0.875)
    store.write_accuracy("2026-06-14", _utc(2026, 6, 13, 22, 0), "latest", "clear", 9.0, 10.0, kind="load")

    first, second = [line for _bucket, line in client.lines]
    assert "learned_share=0.875" in first
    assert "learned_share" not in second


def test_the_temperature_bands_a_model_learned_are_kept_with_it_and_a_broken_one_is_left_out():
    import json

    model = pv_model.PvModel(latitude=52.5, longitude=13.4, fitted_at=_utc(2026, 6, 1, 2, 0))
    model.temperature[("east", "total")] = {30: pv_model.BandStat(factor=0.92, n=40)}
    client = _Client()
    ForecastStore(client, {"bucket_prefix": "ems"}).write_model(model)
    meta_line = [line for _bucket, line in client.lines if line.startswith("forecast_meta")][0]
    assert "temperature" in meta_line and "0.92" in meta_line

    meta = json.dumps({"latitude": 52.5, "longitude": 13.4, "temperature": {"east|total": {"30": [0.92, 40], "35": "x"}}})
    answer = ",result,table,_time,fitted_at,model\n,_result,0,2026-06-01T02:00:00Z," + str(_utc(2026, 6, 1, 2, 0)) + ',"' + meta.replace('"', '""') + '"\n'
    read = ForecastStore(_Client([answer, ""]), {"bucket_prefix": "ems"}).read_model()

    assert read.temperature == {("east", "total"): {30: pv_model.BandStat(factor=0.92, n=40)}}


def test_the_hours_of_air_temperature_held_are_counted_per_utc_day():
    answer = ",result,table,_start,_stop,_time,_value\n,_result,0,2026-06-01T00:00:00Z,2026-06-03T00:00:00Z,2026-06-01T00:00:00Z,24\n,_result,0,2026-06-01T00:00:00Z,2026-06-03T00:00:00Z,2026-06-02T00:00:00Z,7\n"
    client = _Client([answer])

    days = ForecastStore(client, {"bucket_prefix": "ems"}).temperature_days(_utc(2026, 6, 1, 0, 0), _utc(2026, 6, 3, 0, 0), "52.50_13.40")

    assert days == {_utc(2026, 6, 1, 0, 0): 24, _utc(2026, 6, 2, 0, 0): 7}
    assert 'r._measurement == "weather_temperature"' in client.queries[0] and 'r["place"] == "52.50_13.40"' in client.queries[0]


def test_a_learned_model_carries_the_most_each_device_charged():
    start = _utc(2026, 6, 1, 6, 0)
    slots = [DeviceSlot(start=start + index * HALF, device="d", solar={pv_model.TOTAL: 300.0}, soc=50.0, max_soc=100.0, pack_out=float(index * 10)) for index in range(40)]

    model = pv_model.fit(slots, {}, latitude=52.5, longitude=13.4, now=start + DAY)

    assert model.charge_ceilings["d"] == pytest.approx(390.0)

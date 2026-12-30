# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the dashboard's Forecast page reads: the status file, and the series of its views.

A fake InfluxDB answers each Flux query by what it asks for, so the tests can
say which bucket and measurement a view reads and how the answer becomes the
page's series. Nothing here writes.
"""

import calendar
import json

import pytest

from dashboard import forecast_api
from ems.forecast import pv_model
from ems.file_io import atomic_write_bytes
from ems.paths import resolve_forecast_status_path

pytestmark = pytest.mark.unit

NOW = calendar.timegm((2026, 6, 15, 10, 0, 0))


def _config(tmp_path, **forecast):
    path = tmp_path / "config.json"
    section = {"enabled": True, "latitude": 52.5, "longitude": 13.4, **forecast}
    path.write_text(json.dumps({"forecast": section, "devices": [{"name": "a", "battery_kwh": 2.0}, {"name": "b", "battery_kwh": 1.0}]}), encoding="utf-8")
    return str(path)


def _status(tmp_path, snapshot=None):
    runtime = tmp_path / "runtime-state.json"
    atomic_write_bytes(resolve_forecast_status_path(runtime), json.dumps({"state": "ok", "snapshot": snapshot or {"zone": "Europe/Berlin", "issued_at": NOW}}).encode("utf-8"))
    return str(runtime)


class Client:
    def __init__(self, answers):
        self.answers = answers
        self.queries = []

    def query_csv(self, flux):
        self.queries.append(flux)
        for marker, answer in self.answers:
            if marker in flux:
                return answer
        return ""


class Provider:
    def __init__(self, client):
        self._client = client
        self.config = {"bucket_prefix": "ems"}

    def client(self):
        return self._client


def test_the_status_says_whether_the_forecast_is_on_and_placed_and_carries_the_file(tmp_path):
    runtime = _status(tmp_path)

    payload = forecast_api.status_payload(_config(tmp_path), runtime)

    assert payload["enabled"] is True and payload["placed"] is True
    assert payload["status"]["state"] == "ok"
    assert forecast_api.status_payload(_config(tmp_path, enabled=False, latitude=None), str(tmp_path / "elsewhere" / "runtime-state.json")) == {"enabled": False, "placed": False, "status": None}


def test_the_forecast_page_has_words_for_every_reason_a_broker_is_refused():
    from pathlib import Path

    from ems.config import FORECAST_PUBLISH_REFUSALS
    from ems.forecast.publish import PUBLISH_ERRORS

    source = (Path(__file__).resolve().parents[1] / "frontend" / "dashboard-modern" / "src" / "lib" / "forecast.js").read_text(encoding="utf-8")
    reasons = source[source.index("const PUBLISH_REASONS"):]
    reasons = reasons[: reasons.index("});")]

    assert [code for code in (*FORECAST_PUBLISH_REFUSALS, *PUBLISH_ERRORS) if f"{code}:" not in reasons] == []


def test_the_page_reads_the_switch_and_the_place_as_the_ems_does_from_the_runtime_state(tmp_path):
    runtime = _status(tmp_path)
    config = _config(tmp_path, enabled=False, latitude=None, longitude=None)
    (tmp_path / "runtime-state.json").write_text(json.dumps({"forecast": {"enabled": True, "latitude": 48.14, "longitude": 11.58}}), encoding="utf-8")

    payload = forecast_api.status_payload(config, runtime)

    assert payload["enabled"] is True and payload["placed"] is True
    assert forecast_api.series_payload(None, config, runtime, {}) == {"available": False, "reason": "not_configured"}


def test_the_page_reads_a_torn_runtime_state_from_its_last_good_copy_as_the_ems_does(tmp_path):
    from ems.runtime_state import last_good_runtime_state_path

    runtime = _status(tmp_path)
    config = _config(tmp_path, enabled=False, latitude=None, longitude=None)
    (tmp_path / "runtime-state.json").write_text("{ torn", encoding="utf-8")
    with open(last_good_runtime_state_path(runtime), "w", encoding="utf-8") as handle:
        json.dump({"forecast": {"enabled": True, "latitude": 48.14, "longitude": 11.58}, "devices": {}}, handle)

    payload = forecast_api.status_payload(config, runtime)

    assert payload["enabled"] is True and payload["placed"] is True


def test_the_weather_shown_is_the_weather_of_the_place_the_forecast_runs_for(tmp_path):
    client = Client([])
    settings = forecast_api.forecast_settings({"forecast": {"enabled": True}}, {"forecast": {"latitude": 48.14, "longitude": 11.58}})

    forecast_api.weather_series(forecast_api.ForecastStore(client, {"bucket_prefix": "ems"}), settings, "48h", NOW)

    assert len(client.queries) == 3
    assert all('r["place"] == "48.14_11.58"' in flux for flux in client.queries)


def test_the_cloudless_sky_and_the_suns_paths_served_signed_out_come_from_the_place_on_its_grid():
    """Fitted back, they would give the place to a few metres; on the 0.02° grid they give no more than Open-Meteo gets."""

    store = forecast_api.ForecastStore(Client([]), {"bucket_prefix": "ems"})
    exact = forecast_api.forecast_settings({"forecast": {"enabled": True, "latitude": 52.51234, "longitude": 13.41234}})
    grid = forecast_api.forecast_settings({"forecast": {"enabled": True, "latitude": 52.52, "longitude": 13.42}})

    served = forecast_api.weather_series(store, exact, "48h", NOW)

    assert max(value for value in served["clear_sky"] if value is not None) > 500
    assert served["clear_sky"] == forecast_api.weather_series(store, grid, "48h", NOW)["clear_sky"]
    assert forecast_api._sun_path(exact, NOW - NOW % 86400) == forecast_api._sun_path(grid, NOW - NOW % 86400)


def test_a_switched_off_forecast_or_a_missing_influxdb_has_no_series(tmp_path):
    runtime = _status(tmp_path)

    assert forecast_api.series_payload(Provider(Client([])), _config(tmp_path, enabled=False), runtime, {}) == {"available": False, "reason": "disabled"}
    assert forecast_api.series_payload(None, _config(tmp_path), runtime, {}) == {"available": False, "reason": "not_configured"}
    assert forecast_api.series_payload(Provider(Client([])), _config(tmp_path), runtime, {"view": ["nope"]})["reason"] == "unknown_view"


def test_today_sums_the_devices_pv_weighs_their_charge_by_battery_size_and_keeps_what_was_forecast_and_when(tmp_path):
    actual = (
        ",result,table,_time,_field,_value,device\n"
        ",_result,0,2026-06-14T22:00:00Z,solar,100,a\n"
        ",_result,0,2026-06-14T22:00:00Z,solar,50,b\n"
        ",_result,1,2026-06-14T22:00:00Z,soc,60,a\n"
        ",_result,1,2026-06-14T22:00:00Z,soc,30,b\n"
        ",_result,2,2026-06-14T22:00:00Z,house_load,400,\n"
    )
    issued = ",result,table,_time,pv_p50,load_p50\n,_result,0,2026-06-14T22:15:00Z,120,350\n"
    made = ",result,table,_value,issued\n,_result,0,1781415900,intraday\n,_result,1,1781373600,dayahead\n"
    client = Client([("union(tables", actual), ('r._measurement == "forecast_day" and r._field == "issued_at")\n  |> last()', made), ('r.issued == "intraday"', issued)])

    data = forecast_api.series_payload(Provider(client), _config(tmp_path), _status(tmp_path), {"view": ["today"]}, now=NOW)

    assert data["start"] == calendar.timegm((2026, 6, 14, 22, 0, 0))
    assert data["time"][0] == data["start"] and len(data["time"]) == 96
    assert data["actual"]["pv"][0] == 150.0
    assert data["actual"]["soc"][0] == 50.0
    assert data["actual"]["load"][0] == 400.0
    assert data["issued"]["intraday"]["pv"][1] == 120.0
    assert data["issued"]["intraday"]["issued_at"] == 1781415900
    assert data["issued"]["dayahead"]["issued_at"] == 1781373600
    assert 'from(bucket: "ems_1m")' in client.queries[0]


def test_the_weather_places_forecast_seen_and_cloudless_irradiance_on_one_grid(tmp_path):
    fine = ",result,table,_time,ghi,seconds\n,_result,0,2026-06-15T09:00:00Z,500,900\n"
    hours = ",result,table,_time,ghi,temperature,cloud_cover,precipitation,snowfall,seconds\n,_result,0,2026-06-15T09:00:00Z,480,18,20,0.4,0,3600\n"
    seen = ",result,table,_time,ghi,seconds\n,_result,0,2026-06-15T09:00:00Z,450,1800\n"
    client = Client([('r["series"] == "fine"', fine), ('r["series"] == "hourly"', hours), ("weather_actual", seen)])

    data = forecast_api.series_payload(Provider(client), _config(tmp_path), _status(tmp_path), {"view": ["weather"], "range": ["24h"]}, now=NOW)

    index = data["time"].index(calendar.timegm((2026, 6, 15, 9, 0, 0)))
    assert data["ghi_forecast"][index] == 500.0
    assert data["ghi_forecast"][index + 1] == 480.0
    assert data["ghi_actual"][index] == 450.0
    assert data["temperature"][index] == 18.0
    assert data["precipitation"][index] == pytest.approx(0.1)
    assert data["clear_sky"][index] > 700


def test_accuracy_lists_each_day_with_both_forecasts_and_leaves_excluded_days_out_of_the_means(tmp_path):
    rows = (
        ",result,table,_time,date,kind,issued,sky,forecast_kwh,actual_kwh,error_percent,excluded\n"
        ",_result,0,2026-06-13T22:00:00Z,2026-06-14,pv,dayahead,clear,10,11,10,false\n"
        ",_result,0,2026-06-13T22:00:00Z,2026-06-14,pv,intraday,clear,10.5,11,4.8,false\n"
        ",_result,0,2026-06-12T22:00:00Z,2026-06-13,pv,dayahead,clear,10,1,-90,true\n"
        ",_result,0,2026-06-11T22:00:00Z,2026-06-12,pv,dayahead,mixed,8,6,-25,false\n"
    )
    data = forecast_api.series_payload(Provider(Client([("forecast_accuracy", rows)])), _config(tmp_path), _status(tmp_path), {"view": ["accuracy"], "range": ["7d"]}, now=NOW)

    assert [row["date"] for row in data["days"]] == ["2026-06-12", "2026-06-13", "2026-06-14"]
    assert data["days"][1]["excluded"] is True
    assert data["summary"]["pv_dayahead"] == {
        "days": 2,
        "deviation_kwh": 3.0,
        "actual_kwh": 17.0,
        "mean_absolute_percent": 17.6,
        "bias_percent": -5.9,
        "hourly_days": 0,
        "hourly_percent": None,
        "learned": None,
        "learning": None,
    }
    assert data["summary"]["pv_intraday"]["days"] == 1


def test_accuracy_gives_each_days_learned_share_and_a_pv_forecasts_range_apart_for_learned_and_learning_days(tmp_path):
    rows = (
        ",result,table,_time,date,kind,issued,sky,forecast_kwh,actual_kwh,error_percent,excluded,learned_share\n"
        ",_result,0,2026-06-13T22:00:00Z,2026-06-14,pv,latest,clear,10,11,10,false,1.0\n"
        ",_result,0,2026-06-12T22:00:00Z,2026-06-13,pv,latest,clear,10,9,-10,false,0.95\n"
        ",_result,0,2026-06-11T22:00:00Z,2026-06-12,pv,latest,mixed,8,6,-25,false,0.94\n"
        ",_result,0,2026-06-10T22:00:00Z,2026-06-11,pv,latest,mixed,5,4,-20,false,\n"
        ",_result,0,2026-06-10T22:00:00Z,2026-06-11,load,latest,mixed,9,10,11.1,false,\n"
    )
    data = forecast_api.series_payload(Provider(Client([("forecast_accuracy", rows)])), _config(tmp_path), _status(tmp_path), {"view": ["accuracy"], "range": ["7d"]}, now=NOW)

    assert data["learned_day_share"] == 0.95
    assert [row["pv_latest_learned"] for row in data["days"]] == [None, 0.94, 0.95, 1.0]
    summary = data["summary"]["pv_latest"]
    assert summary["days"] == 4
    assert (summary["learned"]["days"], summary["learned"]["deviation_kwh"], summary["learned"]["actual_kwh"]) == (2, 2.0, 20.0)
    assert (summary["learning"]["days"], summary["learning"]["deviation_kwh"], summary["learning"]["actual_kwh"]) == (1, 2.0, 6.0)
    assert "learned" not in data["summary"]["load_latest"]


def test_accuracy_lists_the_live_forecast_beside_the_kept_ones_by_the_same_rules(tmp_path):
    rows = (
        ",result,table,_time,date,kind,issued,sky,forecast_kwh,actual_kwh,error_percent,excluded,hourly_deviation_kwh,hourly_actual_kwh\n"
        ",_result,0,2026-06-13T22:00:00Z,2026-06-14,pv,dayahead,clear,10,11,10,false,3,11\n"
        ",_result,0,2026-06-13T22:00:00Z,2026-06-14,pv,latest,clear,10.8,11,1.9,false,1,11\n"
        ",_result,0,2026-06-12T22:00:00Z,2026-06-13,pv,latest,clear,3,1,-66.7,true,1,1\n"
        ",_result,0,2026-06-11T22:00:00Z,2026-06-12,pv,latest,mixed,6.5,6,-7.7,false,1,6\n"
        ",_result,0,2026-06-11T22:00:00Z,2026-06-12,load,latest,mixed,9,10,11.1,false,2,10\n"
    )
    data = forecast_api.series_payload(Provider(Client([("forecast_accuracy", rows)])), _config(tmp_path), _status(tmp_path), {"view": ["accuracy"], "range": ["7d"]}, now=NOW)

    day = next(row for row in data["days"] if row["date"] == "2026-06-14")
    assert (day["pv_latest_kwh"], day["pv_latest_error_percent"], day["pv_latest_hourly_deviation_kwh"]) == (10.8, 1.9, 1.0)
    assert data["summary"]["pv_latest"] == {
        "days": 2,
        "deviation_kwh": 0.7,
        "actual_kwh": 17.0,
        "mean_absolute_percent": 4.1,
        "bias_percent": -1.8,
        "hourly_days": 2,
        "hourly_percent": 11.8,
        "learned": None,
        "learning": None,
    }
    assert data["summary"]["load_latest"]["days"] == 1
    assert data["summary"]["pv_dayahead"]["days"] == 1


def test_a_day_the_live_forecast_could_not_score_shows_no_live_figure_and_counts_in_no_range(tmp_path):
    rows = (
        ",result,table,_time,date,kind,issued,sky,forecast_kwh,actual_kwh,error_percent,excluded,hourly_deviation_kwh,hourly_actual_kwh,unscored\n"
        ",_result,0,2026-06-13T22:00:00Z,2026-06-14,pv,dayahead,clear,10,11,10,false,3,11,\n"
        ",_result,0,2026-06-13T22:00:00Z,2026-06-14,pv,latest,unknown,,,,,0,0,true\n"
    )
    data = forecast_api.series_payload(Provider(Client([("forecast_accuracy", rows)])), _config(tmp_path), _status(tmp_path), {"view": ["accuracy"], "range": ["7d"]}, now=NOW)

    day = data["days"][0]
    assert (day["sky"], day["pv_actual_kwh"], day.get("pv_latest_kwh")) == ("clear", 11.0, None)
    assert "pv_latest" not in data["summary"]
    assert data["summary"]["pv_dayahead"]["days"] == 1


def test_a_range_weighs_each_day_by_its_energy_so_a_dark_day_moves_it_little(tmp_path):
    rows = (
        ",result,table,_time,date,kind,issued,sky,forecast_kwh,actual_kwh,error_percent,excluded\n"
        ",_result,0,2026-12-13T23:00:00Z,2026-12-14,pv,dayahead,overcast,0.3,0.1,-66.7,false\n"
        ",_result,0,2026-12-12T23:00:00Z,2026-12-13,pv,dayahead,mixed,5,6,20,false\n"
        ",_result,0,2026-12-11T23:00:00Z,2026-12-12,pv,dayahead,clear,8,7,-12.5,false\n"
    )
    data = forecast_api.series_payload(Provider(Client([("forecast_accuracy", rows)])), _config(tmp_path), _status(tmp_path), {"view": ["accuracy"], "range": ["7d"]}, now=NOW + 183 * 86400)

    summary = data["summary"]["pv_dayahead"]
    assert (summary["deviation_kwh"], summary["actual_kwh"], summary["mean_absolute_percent"]) == (2.2, 13.1, 16.8)
    assert summary["bias_percent"] == -1.5


def test_a_range_counts_its_hours_over_the_hours_each_day_compared(tmp_path):
    rows = (
        ",result,table,_time,date,kind,issued,sky,forecast_kwh,actual_kwh,error_percent,excluded,hourly_deviation_kwh,hourly_actual_kwh\n"
        ",_result,0,2026-06-13T22:00:00Z,2026-06-14,pv,dayahead,clear,10,11,10,false,3,11\n"
        ",_result,0,2026-06-12T22:00:00Z,2026-06-13,pv,dayahead,mixed,8,6,-25,false,4,6\n"
        ",_result,0,2026-06-11T22:00:00Z,2026-06-12,pv,dayahead,mixed,8,6,-25,false,0,0\n"
        ",_result,0,2026-06-10T22:00:00Z,2026-06-11,pv,dayahead,mixed,8,6,-25,false,,\n"
    )
    data = forecast_api.series_payload(Provider(Client([("forecast_accuracy", rows)])), _config(tmp_path), _status(tmp_path), {"view": ["accuracy"], "range": ["7d"]}, now=NOW)

    summary = data["summary"]["pv_dayahead"]
    assert (summary["hourly_days"], summary["hourly_percent"]) == (2, 41.2)
    day = next(row for row in data["days"] if row["date"] == "2026-06-14")
    assert (day["pv_dayahead_hourly_deviation_kwh"], day["pv_dayahead_hourly_actual_kwh"]) == (3.0, 11.0)


def test_the_plant_view_gives_one_inputs_learned_cells_and_the_suns_paths(tmp_path):
    meta = json.dumps({"latitude": 52.5, "longitude": 13.4, "sky_k": {}, "max_power": {"a|total": 900.0}, "kwp": {}, "inputs": {"a": ["solar1", "total"]}, "excluded_days": {}, "samples": 400})
    fitted = NOW - 3600
    meta_row = ",result,table,_time,fitted_at,model\n" + f',_result,0,2026-06-15T09:00:00Z,{fitted},"{meta.replace(chr(34), chr(34) * 2)}"\n'
    cells = ",result,table,_time,device,input,az,el,sky,k,n,spread\n,_result,0,2026-06-15T09:00:00Z,a,total,100,30,clear,1.1,5,0.05\n,_result,0,2026-06-15T09:00:00Z,a,total,110,30,clear,0.9,2,0.05\n"
    client = Client([("forecast_meta", meta_row), ('r._measurement == "pv_model"', cells)])

    data = forecast_api.series_payload(Provider(client), _config(tmp_path), _status(tmp_path), {"view": ["plant"]}, now=NOW)

    assert data["device"] == "a" and data["input"] == pv_model.TOTAL
    assert data["cells"] == [{"az": 100, "el": 30, "sky": "clear", "k": 1.1, "n": 5}]
    assert data["max_power_w"] == 900.0
    assert set(data["paths"]) == {"summer", "winter", "today"}
    assert max(elevation for _azimuth, elevation in data["paths"]["summer"]) > 55
    assert data["model"] == {"fitted_at": fitted, "samples": 400}
    weather = [flux for flux in client.queries if "weather_actual" in flux]
    assert weather and all('r["place"] == "52.50_13.40"' in flux for flux in weather)
    learned = data["learning"]
    assert learned["learned"] == 1 and learned["total"] == 3 * len(learned["positions"])
    assert learned["by_sky"]["clear"]["learned"] == 1 and learned["by_sky"]["mixed"]["learned"] == 0
    assert [100, 30] in learned["positions"]
    assert (learned["finish"], learned["estimated"]) == (None, False)


def test_the_plant_view_estimates_when_the_rest_will_be_learned_from_the_skies_the_model_kept(tmp_path):
    shares = {str(month): {"clear": 0.3, "mixed": 0.3, "overcast": 0.3} for month in range(1, 13)}
    meta = json.dumps({"latitude": 52.5, "longitude": 13.4, "sky_k": {}, "max_power": {}, "kwp": {}, "inputs": {"a": ["total"]}, "excluded_days": {}, "samples": 400, "sky_shares": shares})
    meta_row = ",result,table,_time,fitted_at,model\n" + f',_result,0,2026-06-15T09:00:00Z,{NOW - 3600},"{meta.replace(chr(34), chr(34) * 2)}"\n'
    cells = ",result,table,_time,device,input,az,el,sky,k,n,spread\n,_result,0,2026-06-15T09:00:00Z,a,total,100,30,clear,1.1,5,0.05\n"
    client = Client([("forecast_meta", meta_row), ('r._measurement == "pv_model"', cells)])

    learned = forecast_api.series_payload(Provider(client), _config(tmp_path), _status(tmp_path), {"view": ["plant"]}, now=NOW)["learning"]

    assert learned["estimated"] is True
    assert learned["finish"] is not None and learned["finish"] > NOW


def test_the_plant_view_lists_the_inputs_temperature_bands_from_the_stored_model(tmp_path):
    meta = json.dumps({"latitude": 52.5, "longitude": 13.4, "sky_k": {}, "max_power": {}, "kwp": {}, "inputs": {"a": ["total"]}, "excluded_days": {}, "samples": 400, "temperature": {"a|total": {"30": [0.91, 40], "35": [0.8, 3]}}})
    meta_row = ",result,table,_time,fitted_at,model\n" + f',_result,0,2026-06-15T09:00:00Z,{NOW - 3600},"{meta.replace(chr(34), chr(34) * 2)}"\n'
    cells = ",result,table,_time,device,input,az,el,sky,k,n,spread\n,_result,0,2026-06-15T09:00:00Z,a,total,100,30,clear,1.1,5,0.05\n"
    client = Client([("forecast_meta", meta_row), ('r._measurement == "pv_model"', cells)])

    data = forecast_api.series_payload(Provider(client), _config(tmp_path), _status(tmp_path), {"view": ["plant"]}, now=NOW)

    assert data["temperature"]["bands"] == [{"band": 30, "factor": 0.91, "n": 40, "learned": True}, {"band": 35, "factor": None, "n": 3, "learned": False}]
    assert (data["temperature"]["learned"], data["temperature"]["total"]) == (1, 2)
    assert any('r._measurement == "weather_temperature"' in flux for flux in client.queries)


def test_the_plant_view_s_string_check_takes_each_half_hours_air_temperature_through_the_learned_band(tmp_path):
    meta = json.dumps(
        {
            "latitude": 52.5,
            "longitude": 13.4,
            "sky_k": {"a|total": {"clear": 1.0, "mixed": 1.0, "overcast": 1.0}},
            "max_power": {},
            "kwp": {},
            "inputs": {"a": ["total"]},
            "excluded_days": {},
            "samples": 400,
            "temperature": {"a|total": {"30": [0.5, 40]}},
        }
    )
    meta_row = ",result,table,_time,fitted_at,model\n" + f',_result,0,2026-06-15T09:00:00Z,{NOW - 3600},"{meta.replace(chr(34), chr(34) * 2)}"\n'
    halves = ["10:00", "10:30", "11:00", "11:30"]
    ends = ["10:30", "11:00", "11:30", "12:00"]
    slots = ",result,table,_time,device,solar,soc,max_soc,pack_out,available\n" + "".join(f",_result,0,2026-06-14T{at}:00Z,a,300,50,100,100,1\n" for at in ends)
    seen = ",result,table,_time,ghi,seconds\n" + "".join(f",_result,0,2026-06-14T{at}:00Z,600,1800\n" for at in halves)
    hot = ",result,table,_time,temperature,seconds\n,_result,0,2026-06-14T10:00:00Z,32,3600\n,_result,0,2026-06-14T11:00:00Z,32,3600\n"
    client = Client([("forecast_meta", meta_row), ('r._measurement == "pv_model"', ""), ("weather_actual", seen), ("weather_temperature", hot), ("zendure_device", slots)])

    data = forecast_api.series_payload(Provider(client), _config(tmp_path), _status(tmp_path), {"view": ["plant"], "device": ["a"]}, now=NOW)

    [entry] = data["strings"]
    assert entry["expected_kwh"] == pytest.approx(0.6)
    assert entry["share"] == pytest.approx(1.0)


def test_the_plant_view_leaves_out_an_input_without_a_panel(tmp_path):
    peaks = {"a|total": 900.0, "a|solar1": 0.0, "a|solar2": 450.0}
    meta = json.dumps({"latitude": 52.5, "longitude": 13.4, "sky_k": {}, "max_power": peaks, "kwp": {}, "inputs": {"a": ["solar1", "solar2", "total"]}, "excluded_days": {}, "samples": 400})
    meta_row = ",result,table,_time,fitted_at,model\n" + f',_result,0,2026-06-15T09:00:00Z,{NOW - 3600},"{meta.replace(chr(34), chr(34) * 2)}"\n'
    client = Client([("forecast_meta", meta_row)])

    data = forecast_api.series_payload(Provider(client), _config(tmp_path), _status(tmp_path), {"view": ["plant"], "input": ["solar1"]}, now=NOW)

    assert data["inputs"] == ["solar2", pv_model.TOTAL]
    assert data["input"] == pv_model.TOTAL
    assert [entry["input"] for entry in data["strings"]] == ["solar2", pv_model.TOTAL]


def test_the_dashboard_answers_both_forecast_paths():
    from dashboard.api_paths import is_ems_api_path

    assert is_ems_api_path("/api/forecast")
    assert is_ems_api_path("/api/forecast/series")


def test_a_device_the_installation_does_not_have_never_reaches_the_query(tmp_path):
    """The page is readable signed out; a device name is checked against the configuration before Flux sees it."""

    client = Client([])
    hostile = 'a" or true) |> to(bucket: "ems_raw'

    data = forecast_api.series_payload(Provider(client), _config(tmp_path), _status(tmp_path), {"view": ["today"], "device": [hostile]}, now=NOW)

    assert data["available"] is True
    assert all(hostile not in flux and "r.device ==" not in flux for flux in client.queries)
    assert data["actual"]["load"] is not None


def test_a_known_device_is_quoted_into_the_query():
    assert forecast_api.flux_string('a"b\\c${x}') == 'a\\"b\\\\c\\${x}'


def _flows_answer(days=30, export_wh=900.0, import_wh=600.0):
    """A month of days: a noon half-hour that exported, an evening one that imported, as the forecast bucket keeps them."""

    rows = [",result,table,_time,source,export_wh,import_wh,unused_full_wh,surplus_wh"]
    start = NOW - NOW % 86400 - days * 86400
    for day in range(days):
        base = start + day * 86400
        rows.append(f",_result,0,{_iso(base + 11 * 3600)},measured,{export_wh},0,100,0")
        rows.append(f",_result,0,{_iso(base + 19 * 3600)},measured,0,{import_wh},0,0")
    return "\n".join(rows) + "\n"


def _iso(epoch):
    from datetime import datetime, timezone

    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _priced_config(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "forecast": {"enabled": True, "latitude": 52.5, "longitude": 13.4},
                "devices": [{"name": "a", "battery_kwh": 2.0, "max_charge_power_w": 1200, "max_power": 800}, {"name": "b", "battery_kwh": 1.0}],
                "energy_savings": {"price_per_kwh": 0.31, "currency": "CHF"},
            }
        ),
        encoding="utf-8",
    )
    return str(path)


@pytest.fixture(autouse=True)
def _fresh_calculator_caches():
    forecast_api._STEPS_CACHE.clear()
    forecast_api._CURVE_CACHE.clear()
    yield
    forecast_api._STEPS_CACHE.clear()
    forecast_api._CURVE_CACHE.clear()


def test_the_calculator_replays_the_stored_year_with_the_energy_page_s_price(tmp_path):
    client = Client([("forecast_flow", _flows_answer())])

    answer = forecast_api.calculator_payload(Provider(client), _priced_config(tmp_path), _status(tmp_path), {"scenario": ["pack"], "capacity_kwh": ["1"]}, now=NOW)

    assert answer["available"] and answer["currency"] == "CHF"
    assert answer["prices"]["price_per_kwh"] == 0.31
    assert answer["scenario"]["charge_w"] == 1200.0 and answer["scenario"]["share"] == 0.5
    assert answer["year"]["scaled"] and answer["year"]["delivered_kwh"] > 0
    assert len(answer["curve"]) == forecast_api.calculator.CURVE_POINTS
    assert '"forecast_flow"' in client.queries[0] and 'from(bucket: "ems_forecast")' in client.queries[0]


def test_the_curve_is_left_out_when_asked_and_reused_while_only_the_size_changes(tmp_path):
    client = Client([("forecast_flow", _flows_answer())])
    config, runtime = _priced_config(tmp_path), _status(tmp_path)
    first = forecast_api.calculator_payload(Provider(client), config, runtime, {"scenario": ["device"], "capacity_kwh": ["1"]}, now=NOW)

    sized = forecast_api.calculator_payload(Provider(client), config, runtime, {"scenario": ["device"], "capacity_kwh": ["3"]}, now=NOW + 1)
    without = forecast_api.calculator_payload(Provider(client), config, runtime, {"scenario": ["device"], "capacity_kwh": ["3"], "curve": ["0"]}, now=NOW + 2)

    assert sized["curve"] is first["curve"]
    assert without["curve"] is None and without["year"] == sized["year"]
    assert len(client.queries) == 1


def test_a_number_that_is_not_one_falls_back_to_its_default(tmp_path):
    client = Client([("forecast_flow", _flows_answer())])
    query = {"scenario": ["device"], "price_per_kwh": ["nan"], "lifetime_years": ["inf"], "efficiency": ["NaN"]}

    answer = forecast_api.calculator_payload(Provider(client), _priced_config(tmp_path), _status(tmp_path), query, now=NOW)

    assert answer["prices"]["price_per_kwh"] == 0.31 and answer["prices"]["lifetime_years"] == 15.0
    assert answer["scenario"]["efficiency"] == forecast_api.calculator.DEFAULTS["device"]["efficiency"]


def test_the_calculator_says_why_it_has_no_answer(tmp_path):
    runtime = _status(tmp_path)

    assert forecast_api.calculator_payload(None, _config(tmp_path, enabled=False), runtime, {}) == {"available": False, "reason": "disabled"}
    assert forecast_api.calculator_payload(None, _config(tmp_path), runtime, {}) == {"available": False, "reason": "not_configured"}
    assert forecast_api.calculator_payload(Provider(Client([])), _config(tmp_path), runtime, {}, now=NOW) == {"available": False, "reason": "no_history"}


def test_the_unused_view_sums_the_year_by_month_and_carries_what_the_calculator_starts_from(tmp_path):
    client = Client([("forecast_flow", _flows_answer(days=3)), ("forecast_efficiency", "")])

    payload = forecast_api.series_payload(Provider(client), _priced_config(tmp_path), _status(tmp_path), {"view": ["unused"]}, now=NOW)

    assert payload["available"] and payload["view"] == "unused"
    assert payload["totals"]["export_kwh"] == pytest.approx(2.7) and payload["totals"]["unused_full_kwh"] == pytest.approx(0.3)
    assert payload["coverage"]["measured_days"] == pytest.approx(6 / 48, abs=0.05) and payload["coverage"]["modelled_days"] == 0
    assert payload["months"] and sum(row["export_kwh"] for row in payload["months"]) == pytest.approx(2.7)
    defaults = payload["defaults"]
    assert defaults["price_per_kwh"] == 0.31 and defaults["currency"] == "CHF"
    assert defaults["scenarios"]["pack"]["charge_w"] == 1200.0 and defaults["scenarios"]["device"]["standby_w"] == 4.0
    assert defaults["measured"] == {"pack": None, "device": None}


def test_the_efficiency_view_shows_configured_devices_only(tmp_path):
    rows = [",result,table,_time,device,direct_n,direct_sx,direct_sy,direct_sxx,direct_sxy,idle_n,idle_sum"]
    for device in ("a", "gone"):
        rows.append(f",_result,0,{_iso(NOW - 2 * 86400)},{device},30,6000,6840,1300000,1488000,30,90")
    client = Client([("forecast_efficiency", "\n".join(rows) + "\n")])

    payload = forecast_api.series_payload(Provider(client), _config(tmp_path), _status(tmp_path), {"view": ["efficiency"], "range": ["bogus"]}, now=NOW)

    assert payload["range"] == "30d"
    assert list(payload["devices"]) == ["a"]
    assert payload["devices"]["a"]["idle_w"] == 3.0
    assert payload["all"]["days"] == 1


def test_the_dashboard_answers_the_calculator_path():
    from dashboard.api_paths import is_ems_api_path

    assert is_ems_api_path("/api/forecast/calculator")


def test_the_plant_view_s_string_check_leaves_out_a_half_hour_at_the_charge_ceiling_the_model_learned(tmp_path):
    meta = json.dumps(
        {
            "latitude": 52.5,
            "longitude": 13.4,
            "sky_k": {"a|total": {"clear": 1.0, "mixed": 1.0, "overcast": 1.0}},
            "max_power": {},
            "kwp": {},
            "inputs": {"a": ["total"]},
            "excluded_days": {},
            "charge_ceilings": {"a": 1000.0},
            "samples": 400,
        }
    )
    fitted = NOW - 3600
    meta_row = ",result,table,_time,fitted_at,model\n" + f',_result,0,2026-06-15T09:00:00Z,{fitted},"{meta.replace(chr(34), chr(34) * 2)}"\n'
    slots = (
        ",result,table,_time,device,solar,soc,max_soc,pack_out,available\n"
        ",_result,0,2026-06-14T10:30:00Z,a,600,50,100,100,1\n"
        ",_result,0,2026-06-14T11:00:00Z,a,100,50,100,990,1\n"
    )
    seen = ",result,table,_time,ghi,seconds\n,_result,0,2026-06-14T10:00:00Z,600,1800\n,_result,0,2026-06-14T10:30:00Z,600,1800\n"
    client = Client([("forecast_meta", meta_row), ('r._measurement == "pv_model"', ""), ("weather_actual", seen), ("zendure_device", slots)])

    data = forecast_api.series_payload(Provider(client), _config(tmp_path), _status(tmp_path), {"view": ["plant"], "device": ["a"]}, now=NOW)

    [entry] = data["strings"]
    assert entry["actual_kwh"] == pytest.approx(0.3)
    assert not entry["low"]

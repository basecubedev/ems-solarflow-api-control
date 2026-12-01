# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Grid meters kept switched off beside the active one (#430).

config.json keeps one active ``grid_meter`` and, in
``grid_meter_alternatives``, complete meter blocks the EMS never reads. The
Admin console loads each meter with the stored meter it shows (``source``),
so switching one on moves its stored block, secrets and hand-written keys
included, and the active one goes off in its place.
"""

import json

import pytest

from admin.maintenance_config import load_maintenance_config, preview_maintenance_config
from ems import config as cfg

pytestmark = [
    pytest.mark.admin,
    pytest.mark.maintenance,
    pytest.mark.contract,
    pytest.mark.simulation,
]


@pytest.fixture(autouse=True)
def _isolate(isolated_install_root):
    return isolated_install_root


TOKEN = "0123456789ABCDEF0123456789ABCDEF"
HOMEWIZARD = {"type": "homewizard_p1", "ip": "192.168.1.60", "port": 443, "serial": "5c2fafabcdef", "pairing_name": "local/ems", "token": TOKEN, "note": "by hand"}
SHELLY = {"type": "shelly", "ip": "192.168.1.50"}


def _config(**extra):
    return {
        "system": {"max_total_power": 1600},
        "devices": [{"name": "WR1", "ip": "192.168.1.100", "sn": "AAA", "max_power": 800}],
        "grid_meter": dict(SHELLY),
        **extra,
    }


def _write(tmp_path, data):
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "config" / "config.json").write_text(json.dumps(data), encoding="utf-8")


def _preview(tmp_path, draft):
    result = preview_maintenance_config(draft, base_dir=str(tmp_path))
    assert result["status"] == "ok"
    return result


def test_each_meter_is_loaded_with_the_stored_meter_it_shows_and_without_its_secret(tmp_path):
    _write(tmp_path, _config(grid_meter_alternatives=[dict(HOMEWIZARD)]))

    draft = load_maintenance_config(base_dir=str(tmp_path))["draft"]

    assert draft["grid_meter"]["source"] == "active"
    alternative = draft["grid_meter_alternatives"][0]
    assert (alternative["source"], alternative["type"], alternative["has_token"]) == ("alternative:0", "homewizard_p1", True)
    assert TOKEN not in json.dumps(draft)


def test_switching_a_kept_meter_on_moves_its_stored_block_and_keeps_the_active_one_off(tmp_path):
    _write(tmp_path, _config(grid_meter_alternatives=[dict(HOMEWIZARD)]))
    draft = load_maintenance_config(base_dir=str(tmp_path))["draft"]
    draft["grid_meter"], draft["grid_meter_alternatives"] = draft["grid_meter_alternatives"][0], [draft["grid_meter"]]

    result = _preview(tmp_path, draft)

    assert result["validation"]["ok"], result["validation"]["errors"]
    preview = result["preview"]
    assert preview["grid_meter"]["type"] == "homewizard_p1" and preview["grid_meter"]["note"] == "by hand"
    assert preview["grid_meter"]["token"] != TOKEN
    assert preview["grid_meter_alternatives"] == [SHELLY]
    assert any(row["path"].startswith("grid_meter") for row in result["diff"]["changes"] + result["diff"].get("added", []))


def test_the_stored_secret_reaches_the_file_with_the_meter_it_belongs_to(tmp_path):
    from admin.maintenance_config import prepare_maintenance_config_apply

    _write(tmp_path, _config(grid_meter_alternatives=[dict(HOMEWIZARD)]))
    loaded = load_maintenance_config(base_dir=str(tmp_path))
    draft = loaded["draft"]
    draft["grid_meter"], draft["grid_meter_alternatives"] = draft["grid_meter_alternatives"][0], [draft["grid_meter"]]

    prepared = prepare_maintenance_config_apply(draft, loaded["revision"], base_dir=str(tmp_path))

    written = json.loads(prepared["payload"])
    assert written["grid_meter"]["token"] == TOKEN
    assert written["grid_meter_alternatives"] == [SHELLY]


def test_another_meter_set_up_keeps_the_active_one_switched_off(tmp_path):
    _write(tmp_path, _config())
    draft = load_maintenance_config(base_dir=str(tmp_path))["draft"]
    draft["grid_meter_alternatives"] = [draft["grid_meter"]]
    draft["grid_meter"] = {"present": True, "type": "ecotracker", "ip": "192.168.1.70"}

    preview = _preview(tmp_path, draft)["preview"]

    assert preview["grid_meter"]["type"] == "ecotracker" and preview["grid_meter"]["ip"] == "192.168.1.70"
    assert preview["grid_meter_alternatives"] == [SHELLY]


def test_a_kept_meter_removed_leaves_the_file_and_a_draft_without_the_list_keeps_them(tmp_path):
    _write(tmp_path, _config(grid_meter_alternatives=[dict(HOMEWIZARD)]))
    draft = load_maintenance_config(base_dir=str(tmp_path))["draft"]

    without_list = {key: value for key, value in draft.items() if key != "grid_meter_alternatives"}
    assert _preview(tmp_path, without_list)["preview"]["grid_meter_alternatives"][0]["type"] == "homewizard_p1"

    draft["grid_meter_alternatives"] = []
    assert "grid_meter_alternatives" not in _preview(tmp_path, draft)["preview"]


def test_an_unchanged_apply_changes_nothing_and_a_kept_meter_needs_a_type(tmp_path):
    _write(tmp_path, _config(grid_meter_alternatives=[dict(HOMEWIZARD)]))
    draft = load_maintenance_config(base_dir=str(tmp_path))["draft"]

    assert _preview(tmp_path, draft)["changed"] is False

    draft["grid_meter_alternatives"].append({"present": True, "type": "", "ip": ""})
    codes = [issue["code"] for issue in _preview(tmp_path, draft)["validation"]["errors"]]
    assert "grid_meter_alternative_invalid" in codes



@pytest.mark.parametrize("stored", [["by hand", dict(HOMEWIZARD), None], [], {"type": "shelly"}])
def test_what_the_console_cannot_show_of_the_list_stays_as_written(tmp_path, stored):
    _write(tmp_path, _config(grid_meter_alternatives=stored))
    draft = load_maintenance_config(base_dir=str(tmp_path))["draft"]

    assert _preview(tmp_path, draft)["changed"] is False

    draft["grid_meter_alternatives"] = []
    expected = ["by hand", None] if isinstance(stored, list) and stored else stored
    assert _preview(tmp_path, draft)["preview"]["grid_meter_alternatives"] == expected

def test_the_ems_builds_its_meter_from_the_active_block_and_leaves_the_kept_ones_as_written():
    from ems.clients import ShellyClient, create_grid_meter_client

    config = cfg.apply_runtime_config_defaults(_config(grid_meter_alternatives=[dict(HOMEWIZARD), {"type": "mqtt"}]))

    assert isinstance(create_grid_meter_client(config["grid_meter"], None), ShellyClient)
    assert config["grid_meter_alternatives"] == [HOMEWIZARD, {"type": "mqtt"}]


def test_a_found_meter_in_the_active_ones_place_keeps_its_hand_written_keys_unless_that_one_is_kept(tmp_path):
    """A meter without a source edits the stored active one, as before #430; once that one is kept, it starts empty."""

    _write(tmp_path, _config(grid_meter={**SHELLY, "channels": ["a"], "note": "by hand"}))
    draft = load_maintenance_config(base_dir=str(tmp_path))["draft"]
    draft["grid_meter"] = {"present": True, "type": "shelly", "ip": "192.168.1.51"}

    assert _preview(tmp_path, draft)["preview"]["grid_meter"] == {**SHELLY, "ip": "192.168.1.51", "channels": ["a"], "note": "by hand"}

    draft["grid_meter_alternatives"] = [load_maintenance_config(base_dir=str(tmp_path))["draft"]["grid_meter"]]
    assert _preview(tmp_path, draft)["preview"]["grid_meter"] == {"type": "shelly", "ip": "192.168.1.51"}


def test_an_active_meter_without_a_type_is_refused(tmp_path):
    """Set up another grid meter and save before choosing one: the EMS would read an empty Shelly and write nothing."""

    _write(tmp_path, _config())
    draft = load_maintenance_config(base_dir=str(tmp_path))["draft"]
    draft["grid_meter_alternatives"] = [draft["grid_meter"]]
    draft["grid_meter"] = {"present": True, "type": "", "ip": ""}

    codes = [issue["code"] for issue in _preview(tmp_path, draft)["validation"]["errors"]]

    assert "grid_meter_type_missing" in codes


def test_a_stored_meter_without_a_type_still_saves_as_the_ems_reads_it(tmp_path):
    """The EMS reads a typeless grid meter as a Shelly; only a meter set up here must name its type."""

    _write(tmp_path, _config(grid_meter={"ip": "192.168.1.50"}))
    draft = load_maintenance_config(base_dir=str(tmp_path))["draft"]
    draft["devices"][0]["max_power"] = 700

    codes = [issue["code"] for issue in _preview(tmp_path, draft)["validation"]["errors"]]

    assert "grid_meter_type_missing" not in codes


def test_the_hardware_a_held_edit_is_checked_against_is_every_hardware_part_of_the_draft():
    """A paired registry: the console's stale guard (INSTALLED) and the parts the server's draft holds besides the settings."""

    import re
    from pathlib import Path

    from admin.maintenance_config import build_maintenance_draft

    source = (Path(__file__).resolve().parents[1] / "frontend/admin-modern/src/state/settings.svelte.js").read_text(encoding="utf-8")
    installed = re.search(r"const INSTALLED = Object\.freeze\(\[([^\]]*)\]\)", source).group(1)
    names = [name.strip().strip('"') for name in installed.split(",") if name.strip()]

    assert sorted(names) == sorted(set(build_maintenance_draft(_config()).keys()) - {"features"})


def test_a_stored_meter_without_a_type_is_kept_switched_off_as_it_is(tmp_path):
    """Read as a Shelly by the EMS; kept beside the meter switched on in its place, not refused."""

    _write(tmp_path, _config(grid_meter={"ip": "192.168.1.50"}, grid_meter_alternatives=[{"type": "ecotracker", "ip": "192.168.1.70"}]))
    draft = load_maintenance_config(base_dir=str(tmp_path))["draft"]
    draft["grid_meter"], draft["grid_meter_alternatives"] = draft["grid_meter_alternatives"][0], [draft["grid_meter"]]

    result = _preview(tmp_path, draft)

    assert result["validation"]["ok"], result["validation"]["errors"]
    assert result["preview"]["grid_meter"]["type"] == "ecotracker"
    assert result["preview"]["grid_meter_alternatives"] == [{"ip": "192.168.1.50"}]

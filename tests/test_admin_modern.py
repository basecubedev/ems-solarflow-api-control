# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Contracts of the Modern Admin console at ``/``; the removed Classic console's ``/classic/`` and the old ``/modern/`` addresses answer nothing.

Modern is a build output committed under ``admin/static/modern/``, made from
``frontend/admin-modern/`` and the shared design system in ``frontend/shared/``.
These tests hold the output to the Admin server's CSP, the shared colours and
the licence inventory, and hold the console's vocabulary to the server's: the
words it has for a code are only right while the server still sends that code.
"""

import http.client
import json
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from admin.server import SECURITY_HEADERS, ScanRegistry, create_server
from dashboard.static_files import build_static_asset_index, lookup_static_asset, modern_asset_path
from tests.admin_auth_helpers import authenticate
from tests.modern_frontend import (
    assert_build_matches_source,
    assert_bundled_packages_inventoried,
    assert_font_and_icons_carry_their_notices,
    assert_font_and_icons_inventoried,
    assert_no_colour_literal_outside_the_token_blocks,
    assert_no_inline_script_or_style,
    assert_tab_icon_is_the_mark,
    js_export,
    run_npm_script,
)

pytestmark = [
    pytest.mark.admin,
    pytest.mark.contract,
]

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "admin" / "static"
MODERN = STATIC / "modern"
SOURCE = ROOT / "frontend" / "admin-modern"
MODERN_JS = MODERN / "assets" / "admin.js"
MODERN_CSS = MODERN / "assets" / "admin.css"


def js_list(relative, name):
    """The string items of ``export const NAME = Object.freeze([...])`` in a source module."""

    source = (SOURCE / "src" / relative).read_text(encoding="utf-8")
    match = re.search(rf"export const {name} = Object\.freeze\(\[([^\]]*)\]\)", source)
    assert match, f"{name} not found in {relative}"
    return re.findall(r'"([^"]+)"', match.group(1))


def js_keys(relative, name):
    """The keys of ``export const NAME = Object.freeze({...})`` in a source module."""

    source = (SOURCE / "src" / relative).read_text(encoding="utf-8")
    match = re.search(rf"export const {name} = Object\.freeze\(\{{(.*?)\n?\}}\)", source, re.S)
    assert match, f"{name} not found in {relative}"
    keys = re.findall(r'^\s*(?:"([^"]+)"|([^":\s]+))\s*:', match.group(1), re.M)
    return [quoted or bare for quoted, bare in keys]


@pytest.fixture()
def admin(isolated_install_root):
    srv = create_server("127.0.0.1", 0, registry=ScanRegistry(scan_runner=lambda *a, **k: ([], [])))
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        yield base
    finally:
        srv.shutdown()
        srv.server_close()


def _get(base, path):
    host, port = base.removeprefix("http://").split(":")
    conn = http.client.HTTPConnection(host, int(port), timeout=5)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        conn.close()


def test_the_admin_serves_modern_at_the_root(admin):
    for path in ("/", "/index.html"):
        status, headers, body = _get(admin, path)
        assert status == 200
        assert headers["Content-Type"].startswith("text/html")
        assert headers["Content-Security-Policy"] == SECURITY_HEADERS["Content-Security-Policy"]
        assert b'<div id="app">' in body
    assert _get(admin, "/assets/admin.js")[1]["Content-Type"].startswith("application/javascript")
    assert _get(admin, "/assets/inter-latin-wght-normal.woff2")[1]["Content-Type"] == "font/woff2"
    assert _get(admin, "/fallback.js")[1]["Content-Type"].startswith("application/javascript")
    assert _get(admin, "/admin.js")[0] == 404


@pytest.mark.parametrize("path", ["/modern/", "/modern", "/classic", "/classic/", "/classic/admin.js"])
def test_the_old_addresses_answer_nothing(admin, path):
    assert _get(admin, path)[0] == 404


def test_the_modern_page_needs_no_session_but_every_api_still_does(admin):
    with urllib.request.urlopen(admin + "/") as response:
        assert response.status == 200
    request = urllib.request.Request(admin + "/api/admin/maintenance/overview")
    with pytest.raises(urllib.error.HTTPError) as refused:
        urllib.request.urlopen(request)
    assert refused.value.code in (401, 403)
    authenticate(admin)


def _served(assets, path):
    asset_path = modern_asset_path(path)
    return lookup_static_asset(assets, asset_path) if asset_path else None


def test_the_addresses_map_onto_the_one_tree_and_nothing_outside():
    assets = build_static_asset_index(str(STATIC))
    for path in ("/", "/index.html"):
        assert _served(assets, path)[0].endswith("modern/index.html")
    assert _served(assets, "/classic/") is None
    assert _served(assets, "/classic/admin.css") is None
    assert _served(assets, "/admin.css") is None
    assert _served(assets, "/classic/modern/index.html") is None
    assert _served(assets, "/classic/./modern/index.html") is None
    assert _served(assets, "/../../server.py") is None
    assert _served(assets, "/classic/../../server.py") is None


def test_the_page_carries_no_inline_script_or_style():
    assert_no_inline_script_or_style((MODERN / "index.html").read_text(encoding="utf-8"), MODERN_JS.read_text(encoding="utf-8"))


def test_the_tab_icon_is_the_mark_in_the_token_colours():
    assert_tab_icon_is_the_mark((MODERN / "index.html").read_text(encoding="utf-8"))


def test_no_colour_literal_outside_the_token_blocks():
    assert_no_colour_literal_outside_the_token_blocks(MODERN_CSS.read_text(encoding="utf-8"))


def test_the_bundle_fits_under_the_repository_size_limit():
    assert MODERN_JS.stat().st_size < 512 * 1024


def test_every_bundled_package_is_in_the_licence_inventory():
    assert_bundled_packages_inventoried(MODERN)


def test_the_font_and_icons_shipped_beside_the_bundle_are_inventoried():
    assert_font_and_icons_inventoried(MODERN)


def test_the_font_and_icons_ship_with_their_licence_texts():
    assert_font_and_icons_carry_their_notices(MODERN)


def test_the_unsupported_browser_fallback_loads_before_the_module():
    built = (MODERN / "index.html").read_text(encoding="utf-8")
    assert built.index('<script src="/fallback.js"></script>') < built.index('type="module"')


def test_the_server_sentences_this_console_translates_are_still_the_servers():
    from admin import backup_restore, server

    source = "".join(Path(module.__file__).read_text(encoding="utf-8") for module in (backup_restore, server))
    for sentence in js_keys("lib/errors.js", "KNOWN_SENTENCES"):
        assert f'"{sentence}"' in source, f"the Admin server no longer says {sentence!r}"


def test_the_backup_list_warnings_this_console_translates_are_still_the_servers():
    from admin import backup_restore

    source = Path(backup_restore.__file__).read_text(encoding="utf-8")
    for sentence in js_keys("lib/backups.js", "LIST_WARNINGS"):
        assert f'"{sentence}"' in source, f"backup_restore.py no longer says {sentence!r}"


def test_the_release_notes_this_console_translates_are_still_the_servers():
    import ast

    from admin import image_identity, releases

    sentences = set()
    for module in (releases, image_identity):
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        sentences |= {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)}
    for note in js_keys("lib/updates.js", "RELEASE_NOTES"):
        assert note in sentences or any(note == head + tail for head in sentences for tail in sentences if note.startswith(head)), (
            f"the release catalogue no longer says {note!r}"
        )


def test_the_analytics_backup_reasons_are_the_ones_the_backup_gives():
    import ast

    from ems import backup

    tree = ast.parse(Path(backup.__file__).read_text(encoding="utf-8"))
    given = set()
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef) or function.name not in (
            "evaluate_influxdb_backup", "_influxdb_unsupported",
        ):
            continue
        for node in ast.walk(function):
            if isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    if isinstance(key, ast.Constant) and key.value == "reason" and isinstance(value, ast.Constant) and value.value:
                        given.add(value.value)
    assert given == set(js_list("lib/backups.js", "INFLUX_REASONS"))


def test_the_repair_refusals_modern_names_are_the_ones_the_server_refuses():
    from admin.container_actions import REPAIR_REFUSALS

    assert set(js_list("lib/services.js", "SERVICE_REFUSALS")) == set(REPAIR_REFUSALS)


def test_automatic_features_are_catalogue_features_without_a_switch():
    from ems.config_catalog import get_config_feature_sections

    switchless = {
        section["id"]
        for section in get_config_feature_sections(mode="maintenance")
        if section.get("kind") == "feature"
        and not any(field["path"] == section.get("enabled_path") for field in section.get("fields", []))
    }
    assert set(js_list("lib/settings.js", "AUTOMATIC_FEATURES")) == switchless


def test_the_plan_sentence_this_console_translates_is_still_the_servers():
    from admin import container_actions

    source = Path(container_actions.__file__).read_text(encoding="utf-8")
    for sentence in js_keys("lib/services.js", "PLAN_MESSAGES"):
        assert f'"{sentence}"' in source, f"container_actions.py no longer says {sentence!r}"


def test_the_diagnostics_sentence_this_console_translates_is_still_the_servers():
    from admin import ems_cli

    for sentence in js_keys("lib/diagnostics.js", "UNAVAILABLE_MESSAGES"):
        assert sentence == ems_cli.UNAVAILABLE_MESSAGE


def test_every_grid_meter_the_settings_name_has_a_label_in_the_catalogue():
    from admin.setup_config import grid_meter_variant_catalog
    from ems.config_catalog import GRID_METER_VARIANTS

    catalogue = grid_meter_variant_catalog()
    assert set(catalogue) == set(GRID_METER_VARIANTS)
    assert all(str(variant.get("label") or "").strip() for variant in catalogue.values())


def test_backup_purposes_are_the_backups_own():
    from ems.backup import BACKUP_PURPOSES

    assert tuple(js_list("lib/backups.js", "BACKUP_PURPOSES")) == tuple(BACKUP_PURPOSES)


def test_every_restore_preview_action_has_words_here():
    from itertools import product

    from admin.backup_restore import BackupRestoreService

    actions = {"would_restore_influxdb"}
    for status, policy, follows_key, checksum_ok in product(
        ("new", "conflict", "identical", "outside_project"), ("abort", "keep", "replace"), (False, True), (False, True)
    ):
        entry = {"status": status, "checksum_ok": checksum_ok, "follows_key": follows_key}
        actions.add(BackupRestoreService._preview_action(entry, policy)[0])

    assert actions == set(js_list("lib/backups.js", "FILE_ACTIONS"))


def test_every_restore_step_has_words_here():
    from types import SimpleNamespace

    from admin.backup_restore import BackupRestoreService

    service = BackupRestoreService(after_config_restore=lambda: ("ok", ""))
    targets = [SimpleNamespace(backup_type=kind) for kind in ("config", "databases", "influxdb")]
    steps = service.plan_restore_steps(SimpleNamespace(targets=targets, rollback_enabled=True))

    keys = {re.sub(r"_\d+$", "", step["key"]) for step in steps}
    assert keys == set(js_list("lib/backups.js", "RESTORE_STEPS"))


def test_every_catalogue_feature_has_its_words_here_in_the_catalogues_order():
    from ems.config_catalog import get_config_feature_sections

    features = [section["id"] for section in get_config_feature_sections(mode="maintenance") if section.get("kind") == "feature"]
    assert js_list("lib/settings.js", "FEATURE_IDS") == features


def test_what_a_feature_requires_once_on_names_fields_its_catalogue_section_has():
    from ems.config_catalog import get_config_feature_sections

    source = (SOURCE / "src" / "lib" / "settings.js").read_text(encoding="utf-8")
    block = re.search(r"export const REQUIRED_WHEN_ON = Object\.freeze\(\{(.*?)\n\}\);", source, re.S)
    assert block, "REQUIRED_WHEN_ON not found"
    rules = re.findall(r"(\w+): Object\.freeze\(\{ paths: Object\.freeze\(\[([^\]]*)\]\)", block.group(1))
    assert rules
    sections = {section["id"]: section for section in get_config_feature_sections(mode="maintenance")}
    for feature, paths in rules:
        fields = {field["path"] for field in sections[feature]["fields"]}
        named = re.findall(r'"([^"]+)"', paths)
        assert named and set(named) <= fields, (feature, named)
    names = re.findall(r'(\w+): Object\.freeze\(\{[^\n]*?name: "([^"]+)"', block.group(1))
    assert names == [("forecast", "forecast.place_name")]
    for feature, path in names:
        assert path in {field["path"] for field in sections[feature]["fields"]}, (feature, path)


def test_device_kinds_are_the_ones_the_settings_view_draws():
    from admin import maintenance_config
    from ems.device_identity import EXTERNAL_MQTT_TYPE
    from ems.read_only_devices import READ_ONLY_DEVICE_TYPES

    source = Path(maintenance_config.__file__).read_text(encoding="utf-8")
    from ems.anker import ANKER_DEVICE_TYPE
    from ems.marstek import MARSTEK_DEVICE_TYPE

    kinds = {"local_api", "zendure_mqtt", *READ_ONLY_DEVICE_TYPES, EXTERNAL_MQTT_TYPE, MARSTEK_DEVICE_TYPE, ANKER_DEVICE_TYPE}
    assert '"kind": "local_api"' in source
    assert set(js_list("lib/settings.js", "DEVICE_KINDS")) == kinds


def test_the_console_draws_the_link_fields_the_catalogue_declares():
    from ems.config_catalog import DEVICE_LINK_FIELD_KEYS

    assert js_list("lib/devices.js", "LINK_KEYS") == list(DEVICE_LINK_FIELD_KEYS)


def test_the_read_only_kinds_the_console_draws_are_the_ones_the_ems_only_reads():
    from ems.read_only_devices import READ_ONLY_DEVICE_TYPES

    assert set(js_list("lib/devices.js", "READ_ONLY_KINDS")) == READ_ONLY_DEVICE_TYPES


def devices_value(expression):
    """The JSON value of an expression over the Admin's ``lib/devices.js`` (as ``m``), evaluated by Node."""

    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required to evaluate the Admin's device defaults")
    module = (SOURCE / "src" / "lib" / "devices.js").as_uri()
    script = f"import({json.dumps(module)}).then((m) => process.stdout.write(JSON.stringify({expression})))"
    result = subprocess.run(
        [node, "--input-type=module", "-e", script], cwd=ROOT, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr[-2000:]
    return json.loads(result.stdout)


def test_the_default_ports_the_admin_names_are_the_ones_the_ems_and_the_broker_use():
    from admin.mqtt_broker import DEFAULT_PORT
    from ems.config import (
        E3DC_MODBUS_DEFAULT_PORT,
        E3DC_MODBUS_DEFAULT_UNIT_ID,
        OPENDTU_HTTP_DEFAULT_MAX_AGE_SECONDS,
        OPENDTU_HTTP_DEFAULT_PORT,
        default_mqtt_port,
    )

    e3dc = {"port": E3DC_MODBUS_DEFAULT_PORT, "unit_id": E3DC_MODBUS_DEFAULT_UNIT_ID}
    assert devices_value("m.E3DC_DEFAULTS") == e3dc
    opendtu = {"port": OPENDTU_HTTP_DEFAULT_PORT, "max_age_seconds": OPENDTU_HTTP_DEFAULT_MAX_AGE_SECONDS}
    assert devices_value("m.OPENDTU_DEFAULTS") == opendtu
    mqtt = [default_mqtt_port(False), default_mqtt_port(True)]
    assert devices_value("[m.mqttDefaultPort(false), m.mqttDefaultPort(true)]") == mqtt
    assert DEFAULT_PORT == default_mqtt_port(False)


def test_an_emptied_device_ceiling_names_the_ceiling_the_ems_falls_back_to(tmp_path):
    from types import SimpleNamespace

    from ems import config as cfg
    from ems.config_catalog import build_default_template

    config = build_default_template(1)
    config["system"]["max_device_power"] = 1700
    config["devices"][0].pop("max_power")
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    args = SimpleNamespace(config=str(path), dry_run=False, simulate=False, replay=None, self_test=False)
    snapshot = {name: getattr(cfg, name) for name in dir(cfg) if name.isupper()}
    try:
        cfg.initialize(args, str(tmp_path))
        ceiling = cfg.device_power_ceiling(cfg.CONFIG["devices"][0].get("max_power"))
    finally:
        for name, value in snapshot.items():
            setattr(cfg, name, value)
    features = json.dumps({"system.max_device_power": config["system"]["max_device_power"]})
    named = devices_value(f"m.deviceFallbacks({{ max_power: 800 }}, {features}, new Map()).max_power")
    assert named == ceiling == 1700


def test_the_tls_modes_the_admin_reads_as_plain_are_the_ems_ones():
    from ems.config import _MQTT_TLS_PLAIN_ALIASES

    assert set(js_list("lib/devices.js", "PLAIN_TLS_MODES")) == _MQTT_TLS_PLAIN_ALIASES - {""}


def test_install_states_are_the_detectors():
    from admin import install_state

    states = {value for name, value in vars(install_state).items() if name.startswith("STATE_") and isinstance(value, str)}
    assert set(js_list("lib/health.js", "INSTALL_STATES")) == states


def test_the_unit_tests_of_the_admin_frontend_pass():
    assert len(list((SOURCE / "tests").glob("*.test.js"))) >= 10
    for script in ("test:frontend-shared", "test:admin-modern"):
        if run_npm_script(script) is None:
            pytest.skip("npm is required for the Modern frontend unit tests")


def test_the_committed_build_is_the_build_of_the_committed_source(tmp_path):
    if not assert_build_matches_source(SOURCE / "vite.config.js", MODERN, tmp_path / "modern", "npm run build:admin-modern"):
        pytest.skip("npm ci has not been run; CI runs the same check in its own job")


CATALOG_TEXT_KEYS = ("title", "summary", "label", "description", "help", "port_description", "unit")


def _catalogue_texts():
    """Every text and option value the Admin's two catalogue payloads hand the editor, as JSON carries them."""
    from admin.maintenance_config import _catalog
    from admin.setup_config import build_setup_catalog

    texts, options = set(), set()

    def walk(node):
        if isinstance(node, dict):
            for key in CATALOG_TEXT_KEYS:
                value = node.get(key)
                if isinstance(value, str) and value.strip():
                    texts.add(value)
            for key, value in node.items():
                if key == "options" and isinstance(value, list):
                    options.update(item for item in value if isinstance(item, str))
                    walk([item for item in value if not isinstance(item, str)])
                elif isinstance(value, (dict, list)):
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(json.loads(json.dumps(_catalog())))
    walk(json.loads(json.dumps(build_setup_catalog())))
    return texts, options


def test_every_catalogue_text_and_option_has_its_words_in_every_language():
    texts, options = _catalogue_texts()
    module = SOURCE / "src" / "i18n" / "catalog.js"
    words = js_export(module, "CATALOG_WORDS")
    if words is None:
        pytest.skip("Node is required to read the Modern catalogue words")
    names = set(js_export(module, "CATALOG_NAMES"))
    assert sorted(texts - set(words) - names) == []
    assert sorted((set(words) | names) - texts) == []
    assert not set(words) & names
    for text, entry in words.items():
        assert all(entry.get(lang, "").strip() for lang in ("de", "nl", "fr")), text
    option_words = js_export(module, "CATALOG_OPTIONS")
    option_names = set(js_export(module, "OPTION_NAMES"))
    assert sorted(options - set(option_words) - option_names) == []
    assert sorted((set(option_words) | option_names) - options) == []
    for value, entry in option_words.items():
        assert all(entry.get(lang, "").strip() for lang in ("en", "de", "nl", "fr")), value



def test_the_modern_meter_type_lists_are_the_backends():
    from admin.config_preview import _GRID_TYPES
    from ems.config_catalog import grid_meter_types

    source = (SOURCE / "src" / "lib" / "discovery.js").read_text(encoding="utf-8")
    families = re.search(r"const FAMILY_TYPES = \{(.*?)\};", source, re.S)
    types = re.search(r"const METER_TYPES = new Set\(\[(.*?)\]\);", source, re.S)
    assert families and types
    assert dict(re.findall(r'([a-z0-9_]+): "([a-z0-9_]+)"', families.group(1))) == _GRID_TYPES
    assert set(re.findall(r'"([a-z0-9_]+)"', types.group(1))) == set(grid_meter_types())


def test_the_maturity_levels_and_operations_modern_names_are_the_backends():
    from ems import power_direction
    from ems.mqtt_control import zendure_profiles

    module = SOURCE / "src" / "lib" / "devices.js"
    maturities = js_export(module, "VALIDATION_MATURITIES")
    if maturities is None:
        pytest.skip("Node is required to read the Modern device vocabularies")
    assert set(maturities) == {
        value for name, value in vars(zendure_profiles).items() if name.startswith("VALIDATION_")
    }
    assert set(js_export(module, "DEVICE_OPERATIONS")) == {
        value for name, value in vars(power_direction).items() if name.startswith("OPERATION_") and isinstance(value, str)
    }

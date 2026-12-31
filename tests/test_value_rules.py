# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The one check for an operator's value, and its copy that runs while a value is typed.

``ems/value_rules.py`` is the authority; ``frontend/shared/lib/valueRules.js``
runs the same rules in the browser. They cannot be derived from each other,
so every case below goes through both and they must answer alike.
"""

import json
from pathlib import Path

import pytest

from ems import config_catalog, frost_recorder, runtime_commands, value_rules
from tests.modern_frontend import js_run

pytestmark = [pytest.mark.unit, pytest.mark.config]

ROOT = Path(__file__).resolve().parents[1]
VALUE_RULES_JS = ROOT / "frontend" / "shared" / "lib" / "valueRules.js"
SHARED_STRINGS_JS = ROOT / "frontend" / "shared" / "i18n" / "strings.js"

TEXT_TYPES = frozenset({"text", "password", "secret", "path", "url", "duration", "name_or_none", "setting", "coordinate", "int_or_max"})
"""Types whose value the check takes as text: free words, or a runtime type ``runtime_commands`` reads itself around the check."""

WATTS = {"type": "number", "min": 0, "max": 800}
WHOLE_WATTS = {"type": "integer", "min": 0, "max": 800}
RANGE_0_800 = ("range", {"min": 0, "max": 800})

CASES = [
    ({"type": "number"}, None, None, None),
    ({"type": "number"}, "  ", None, None),
    ({"type": "number", "required": True}, "", None, ("required", {})),
    ({"type": "number"}, "abc", "abc", ("number", {})),
    ({"type": "number"}, "12abc", "12abc", ("number", {})),
    ({"type": "number"}, "0,5", "0,5", ("number", {})),
    ({"type": "number"}, " 0.5 ", 0.5, None),
    ({"type": "number"}, ".5", 0.5, None),
    ({"type": "number"}, "-3", -3, None),
    ({"type": "number"}, "1e3", 1000, None),
    ({"type": "number"}, "1e999", "1e999", ("number", {})),
    ({"type": "number"}, "inf", "inf", ("number", {})),
    ({"type": "number"}, "NaN", "NaN", ("number", {})),
    ({"type": "number"}, "1_000", "1_000", ("number", {})),
    ({"type": "number"}, "0x10", "0x10", ("number", {})),
    ({"type": "number"}, True, True, ("number", {})),
    ({"type": "number"}, [1], [1], ("number", {})),
    ({"type": "number"}, 800.0, 800, None),
    ({"type": "number"}, "99999999999999999999", "99999999999999999999", ("too_large", {})),
    ({"type": "number"}, 1e300, 1e300, ("too_large", {})),
    ({"type": "number", "min": 0.01, "max": 100}, 1e300, 1e300, ("range", {"min": 0.01, "max": 100})),
    ({"type": "integer", "min": 0, "max": 800}, "99999999999999999999", 99999999999999999999, RANGE_0_800),
    (WATTS, "800", 800, None),
    (WATTS, "800.5", 800.5, ("range", {"min": 0, "max": 800})),
    (WATTS, -1, -1, RANGE_0_800),
    ({"type": "number", "min": 0}, -1, -1, ("range", {"min": 0, "max": None})),
    ({"type": "number", "max": 1.5}, 2, 2, ("range", {"min": None, "max": 1.5})),
    ({"type": "float", "min": 0.01, "max": 100.0}, "0.01", 0.01, None),
    (WHOLE_WATTS, "35", 35, None),
    (WHOLE_WATTS, " +35 ", 35, None),
    (WHOLE_WATTS, 35.0, 35, None),
    (WHOLE_WATTS, 35.5, 35.5, ("integer", {})),
    (WHOLE_WATTS, "35.0", "35.0", ("integer", {})),
    (WHOLE_WATTS, "1e2", "1e2", ("integer", {})),
    (WHOLE_WATTS, "900", 900, RANGE_0_800),
    (WHOLE_WATTS, False, False, ("integer", {})),
    ({"type": "int", "min": 1, "max": 3600}, "0", 0, ("range", {"min": 1, "max": 3600})),
    ({"type": "integer"}, "9007199254740991", 9007199254740991, None),
    ({"type": "integer"}, "9007199254740992", "9007199254740992", ("too_large", {})),
    ({"type": "integer"}, -9007199254740992, -9007199254740992, ("too_large", {})),
    ({"type": "boolean"}, True, True, None),
    ({"type": "boolean"}, " Off ", False, None),
    ({"type": "bool"}, "yes", True, None),
    ({"type": "toggle"}, "enabled", True, None),
    ({"type": "boolean"}, 0, False, None),
    ({"type": "boolean"}, 1.0, True, None),
    ({"type": "boolean"}, 2, 2, ("boolean", {})),
    ({"type": "boolean"}, "maybe", "maybe", ("boolean", {})),
    ({"type": "select", "options": ["normal", "reduced", "off"]}, " Reduced ", "reduced", None),
    ({"type": "select", "options": ["normal", "reduced", "off"]}, "fast", "fast", ("choice", {"options": ["normal", "reduced", "off"]})),
    ({"type": "enum", "options": ["a", "b"]}, 1, 1, ("choice", {"options": ["a", "b"]})),
    ({"type": "select", "options": ["shelly"], "accepted": ["zendure_grid_meter_http"]}, "zendure_grid_meter_http", "zendure_grid_meter_http", None),
    ({"type": "select", "options": ["shelly"], "accepted": ["zendure_grid_meter_http"]}, "nope", "nope", ("choice", {"options": ["shelly"]})),
    ({"type": "select"}, " free ", "free", None),
    ({"type": "select", "options": ["raw", "1m"], "open_choices": True}, " 30m ", "30m", None),
    ({"type": "time"}, "7:05", "07:05", None),
    ({"type": "time"}, " 23:59 ", "23:59", None),
    ({"type": "time"}, "24:00", "24:00", ("time", {})),
    ({"type": "time"}, "12:60", "12:60", ("time", {})),
    ({"type": "time"}, "1205", "1205", ("time", {})),
    ({"type": "time"}, 1205, 1205, ("time", {})),
    ({"type": "month_list"}, "10, 11; 12 1", [10, 11, 12, 1], None),
    ({"type": "month_list"}, [3, "4", 3], [3, 4], None),
    ({"type": "month_list"}, "13", "13", ("month_list", {"min": 1, "max": 12})),
    ({"type": "month_list"}, "1.5", "1.5", ("month_list", {"min": 1, "max": 12})),
    ({"type": "month_list"}, [True], [True], ("month_list", {"min": 1, "max": 12})),
    ({"type": "month_list"}, [], [], None),
    ({"type": "month_list", "required": True}, [], [], ("required", {})),
    ({"type": "month_list", "min": 1, "max": 12, "required": True}, ",", [], ("required", {})),
    ({"type": "integer_list"}, "1, 3", [1, 3], None),
    ({"type": "integer_list", "min": 1, "max": 4}, [1, 5], [1, 5], ("range", {"min": 1, "max": 4})),
    ({"type": "integer_list"}, "1, x", "1, x", ("integer_list", {})),
    ({"type": "integer_list"}, [], [], None),
    ({"type": "string_list"}, " a, ,b ", ["a", "b"], None),
    ({"type": "string_list"}, [" a ", ""], ["a"], None),
    ({"type": "string_list"}, [1], [1], ("string_list", {})),
    ({"type": "web_address"}, " https://nominatim.example/search\u00a0", "https://nominatim.example/search", None),
    ({"type": "url_or_none"}, "http://10.0.0.5:8080/search", "http://10.0.0.5:8080/search", None),
    ({"type": "web_address"}, "nominatim.local/search", "nominatim.local/search", ("web_address", {})),
    ({"type": "web_address"}, "ftp://x", "ftp://x", ("web_address", {})),
    ({"type": "web_address"}, "\u3000https://x\u3000", "\u3000https://x\u3000", ("web_address", {})),
    ({"type": "web_address"}, "https://" + "a" * 249, "https://" + "a" * 249, ("web_address", {})),
    ({"type": "web_address"}, "https://" + "a" * 248, "https://" + "a" * 248, None),
    ({"type": "web_address"}, 5, 5, ("web_address", {})),
    ({"type": "web_address"}, "http://192.168.1.20", "http://192.168.1.20", None),
    ({"type": "web_address"}, "https://[fd00::1]:8443/ui?x=1#top", "https://[fd00::1]:8443/ui?x=1#top", None),
    ({"type": "web_address"}, "http://opendtu.local:80/", "http://opendtu.local:80/", None),
    ({"type": "web_address"}, "https://", "https://", ("web_address", {})),
    ({"type": "web_address"}, "https:///path", "https:///path", ("web_address", {})),
    ({"type": "web_address"}, "http://:8080/", "http://:8080/", ("web_address", {})),
    ({"type": "web_address"}, "http://admin:secret@10.0.0.5/", "http://admin:secret@10.0.0.5/", ("web_address", {})),
    ({"type": "web_address"}, "http://user@10.0.0.5/", "http://user@10.0.0.5/", ("web_address", {})),
    ({"type": "web_address"}, "https://a.example\\@b.example/", "https://a.example\\@b.example/", None),
    ({"type": "web_address"}, "https://a@b.example\\c", "https://a@b.example\\c", ("web_address", {})),
    ({"type": "web_address"}, "http://host:port/", "http://host:port/", ("web_address", {})),
    ({"type": "web_address"}, "http://host:123456/", "http://host:123456/", ("web_address", {})),
    ({"type": "web_address"}, "http://host:65535/", "http://host:65535/", None),
    ({"type": "web_address"}, "http://host:65536/", "http://host:65536/", ("web_address", {})),
    ({"type": "web_address"}, "http://host:/", "http://host:/", ("web_address", {})),
    ({"type": "web_address"}, "https://a/" + "\U0001F600" * 123, "https://a/" + "\U0001F600" * 123, None),
    ({"type": "web_address"}, "https://a/" + "\U0001F600" * 124, "https://a/" + "\U0001F600" * 124, ("web_address", {})),
    ({"type": "web_address"}, "https://a/\ud83d", "https://a/\ud83d", None),
    ({"type": "web_address"}, "https://a/" + "\ud83d" * 247, "https://a/" + "\ud83d" * 247, ("web_address", {})),
    ({"type": "web_address"}, "http://host:\u0661/", "http://host:\u0661/", ("web_address", {})),
    ({"type": "web_address"}, "http://my host/", "http://my host/", ("web_address", {})),
    ({"type": "web_address"}, "http://host/a\tb", "http://host/a\tb", ("web_address", {})),
    ({"type": "web_address"}, "javascript:alert(1)", "javascript:alert(1)", ("web_address", {})),
    ({"type": "web_address"}, "HTTP://host/", "HTTP://host/", None),
    ({"type": "web_address"}, "httpſ://host/", "httpſ://host/", ("web_address", {})),
    ({"type": "web_address"}, "\u212attp://host/", "\u212attp://host/", ("web_address", {})),
    ({"type": "web_address"}, " ", None, None),
    ({"type": "time_zone"}, " Europe/Berlin ", "Europe/Berlin", None),
    ({"type": "time_zone"}, "UTC", "UTC", None),
    ({"type": "time_zone"}, "Mars/Olympus", "Mars/Olympus", ("time_zone", {})),
    ({"type": "time_zone"}, "/etc/localtime", "/etc/localtime", ("time_zone", {})),
    ({"type": "time_zone"}, "CET-1CEST,M3.5.0,M10.5.0/3", "CET-1CEST,M3.5.0,M10.5.0/3", ("time_zone", {})),
    ({"type": "time_zone"}, 5, 5, ("time_zone", {})),
    ({"type": "time_zone"}, "", None, None),
    ({"type": "time_zone"}, "Asia/Calcutta", "Asia/Kolkata", None),
    ({"type": "time_zone"}, "europe/berlin", "europe/berlin", ("time_zone", {})),
    ({"type": "time_zone"}, "localtime", "localtime", ("time_zone", {})),
    ({"type": "time_zone", "zones": ["Europe/Berlin"]}, "Europe/Berlin", "Europe/Berlin", None),
    ({"type": "time_zone", "zones": ["Europe/Berlin"]}, "Asia/Kolkata", "Asia/Kolkata", ("time_zone", {})),
    ({"type": "text"}, "  host.local ", "host.local", None),
    ({"type": "password"}, " secret ", "secret", None),
    ({"type": "text", "required": True}, " ", None, ("required", {})),
    ({}, 5, 5, None),
    ({"type": "number", "nonzero": True}, "0", 0, ("nonzero", {})),
    ({"type": "number", "min": 1, "nonzero": True}, 0, 0, ("range", {"min": 1, "max": None})),
    ({"type": "number", "nonzero": True}, "-0.5", -0.5, None),
    ({"type": "integer"}, "\u00a05\u00a0", 5, None),
    ({"type": "integer"}, "\ufeff5", "\ufeff5", ("integer", {})),
    ({"type": "integer"}, "\x1f5", "\x1f5", ("integer", {})),
    ({"type": "boolean"}, "\x85on", "\x85on", ("boolean", {})),
    ({"type": "month_list"}, "1\u00a02", [1, 2], None),
    ({"type": "month_list"}, "1\x1c2", "1\x1c2", ("month_list", {"min": 1, "max": 12})),
    ({"type": "integer"}, "9" * 32, "9" * 32, ("too_large", {})),
    ({"type": "integer", "min": 0, "max": 10}, "9" * 33, "9" * 33, ("integer", {})),
    ({"type": "number"}, "1" * 33, "1" * 33, ("number", {})),
    ({"type": "number", "min": 0, "max": 10}, "1" + "0" * 400, "1" + "0" * 400, ("number", {})),
    ({"type": "integer"}, "1" + "0" * 5000, "1" + "0" * 5000, ("integer", {})),
]


def _answer(checked):
    problem = checked.problem
    return {"value": checked.value, "problem": None if problem is None else {"code": problem.code, "params": problem.params}}


def _expected(value, problem):
    return {"value": value, "problem": None if problem is None else {"code": problem[0], "params": problem[1]}}


@pytest.mark.parametrize("rule,raw,value,problem", CASES)
def test_the_server_reads_each_value_as_the_table_says(rule, raw, value, problem):
    assert _answer(value_rules.check(rule, raw)) == _expected(value, problem)


def test_the_browser_reads_every_value_as_the_server_does():
    table = [{"rule": rule, "raw": raw} for rule, raw, _value, _problem in CASES]
    browser = js_run(
        VALUE_RULES_JS,
        f"process.stdout.write(JSON.stringify({json.dumps(table)}.map((c) => m.checkValue(c.rule, c.raw))));",
    )

    mismatches = [
        (rule, raw, answer)
        for (rule, raw, value, problem), answer in zip(CASES, browser, strict=True)
        if not _agrees(answer, json.loads(json.dumps(_expected(value, problem))))
    ]
    assert mismatches == []


def _agrees(browser, server):
    """The same problem, and where there is none the same value: a value with a problem is only shown as typed."""

    if browser["problem"] != server["problem"]:
        return False
    return server["problem"] is not None or browser["value"] == server["value"]


def test_the_browser_knows_the_servers_kinds_words_and_ranges():
    browser = js_run(
        VALUE_RULES_JS,
        "process.stdout.write(JSON.stringify({kinds: m.KINDS, aliases: m.KIND_ALIASES, on: m.TRUE_WORDS, off: m.FALSE_WORDS, months: m.MONTH_RANGE, connections: m.CONNECTION_RULES, blanks: m.BLANKS, longest: m.LONGEST_NUMBER_TEXT, longestAddress: m.LONGEST_WEB_ADDRESS, largestPort: m.LARGEST_PORT, longestZone: m.LONGEST_ZONE_NAME, legacyZones: m.LEGACY_ZONE_NAMES}));",
    )

    assert set(browser["kinds"]) == value_rules.KINDS
    assert browser["aliases"] == value_rules.KIND_ALIASES
    assert set(browser["on"]) == value_rules.TRUE_WORDS
    assert set(browser["off"]) == value_rules.FALSE_WORDS
    assert tuple(browser["months"]) == value_rules.MONTH_RANGE
    assert browser["connections"] == value_rules.CONNECTION_RULES
    assert browser["blanks"] == value_rules.BLANKS
    assert browser["longest"] == value_rules.LONGEST_NUMBER_TEXT
    assert browser["longestAddress"] == value_rules.LONGEST_WEB_ADDRESS
    assert browser["largestPort"] == value_rules.LARGEST_PORT
    from ems.time_zone import LEGACY_NAMES, LONGEST_NAME

    assert browser["longestZone"] == LONGEST_NAME
    assert browser["legacyZones"] == LEGACY_NAMES


def test_every_problem_the_server_names_has_a_text_in_every_language():
    problems = [
        value_rules.Problem(code, {"min": 1, "max": 2} if code in ("range", "month_list") else {"options": ["a"]} if code == "choice" else {})
        for code in value_rules.PROBLEM_CODES
    ]
    problems += [value_rules.Problem("range", {"min": 1, "max": None}), value_rules.Problem("range", {"min": None, "max": 2})]
    browser = js_run(
        VALUE_RULES_JS,
        f"""const strings = (await import({json.dumps(SHARED_STRINGS_JS.as_uri())})).SHARED_STRINGS;
const problems = {json.dumps([{"code": item.code, "params": item.params} for item in problems])};
process.stdout.write(JSON.stringify(problems.map((p) => {{ const message = m.problemMessage(p); return [message.key, strings[message.key] ?? null]; }})));""",
    )

    for problem, (key, text) in zip(problems, browser, strict=True):
        assert problem.text()
        assert text is not None, key
        assert all(text.get(lang) for lang in ("en", "de", "nl", "fr")), key


def _catalog_fields():
    for section in config_catalog.get_config_catalog()["sections"]:
        yield from section.get("fields", [])


def _runtime_specs():
    specs = runtime_commands.field_specs()
    yield from specs["system"].items()
    yield from specs["devices"].items()
    for fields in specs["sections"].values():
        yield from fields.items()


def test_every_type_a_settings_field_carries_is_one_the_check_reads_or_a_text():
    unknown = sorted(
        {field["type"] for field in _catalog_fields()} | {spec["type"] for _key, spec in _runtime_specs()}
    )
    unread = [kind for kind in unknown if value_rules.kind_of({"type": kind}) == "text" and kind not in TEXT_TYPES]
    assert unread == []


def test_a_grid_meter_type_discovery_writes_is_taken_though_no_form_offers_it():
    field = next(item for item in _catalog_fields() if item["path"] == "grid_meter.type")

    assert set(field["options"]) | set(field["accepted"]) == set(config_catalog.grid_meter_types())
    assert value_rules.problem_of(field, "zendure_grid_meter_http") is None
    assert value_rules.problem_of(field, "no_such_meter").code == "choice"


def test_every_problem_the_table_meets_is_a_named_one():
    met = {problem[0] for _rule, _raw, _value, problem in CASES if problem}

    assert met == value_rules.PROBLEM_CODES


NUMBERS = (-1_000_001, -5000, -201, -200, -1, 0, 1, 5, 200, 201, 5000, 5001, 1_000_000, 0.005, 0.01, 0.5, 100.0, 100.5, float("inf"))




def _writer_takes(action, value):
    from ems.schedule_actions import ScheduleActionError, action_commands

    scope = "device" if action.scope == "device" else action.scope
    try:
        for command, argument in action_commands(action, value):
            runtime_commands.validate_command(scope, command, argument, device="WR1" if scope == "device" else None)
    except (ScheduleActionError, runtime_commands.RuntimeWriteError):
        return False
    return True


def test_the_editor_takes_a_schedule_number_exactly_when_the_writer_does():
    from ems.schedule_actions import ACTIONS, value_rule

    numbers = [action for action in ACTIONS if action.value_type not in ("switch", "choice")]
    disagreements = [
        (action.id, value)
        for action in numbers
        for value in NUMBERS
        if (value_rules.problem_of(value_rule(action), value) is None) != _writer_takes(action, value)
    ]
    assert numbers
    assert disagreements == []


def test_a_schedule_switch_or_choice_has_no_rule_its_control_only_offers_what_the_writer_takes():
    from ems.schedule_actions import ACTIONS, value_rule

    assert [action.id for action in ACTIONS if action.value_type in ("switch", "choice") and value_rule(action) is not None] == []


def test_the_editor_bounds_a_schedule_number_by_the_installation_as_the_overview_sends_it():
    from ems.schedule_actions import schedule_action, value_rule

    schedule_js = ROOT / "frontend" / "dashboard-modern" / "src" / "lib" / "schedule.js"
    overview = {"limits": {"system": {"max_total_power": 1200, "grid_target_charge_w": 150}, "devices": {"WR1": 600}, "fallback_device_max_power": 800, "ac_charge_power_max": 2400}}
    cases = [
        ("total_output_limit", None, {"min": 0, "max": 1200}),
        ("device_output_limit", "WR1", {"min": 0, "max": 600}),
        ("device_output_limit", "WR2", {"min": 0, "max": 800}),
        ("charge_from_grid", "WR1", {"min": 0, "max": 2400}),
        ("grid_target_charge", None, {"min": -150, "max": 150}),
        ("pv_priority", "WR1", {"min": 0.01, "max": 100.0}),
    ]
    for action_id, device, bounds in cases:
        action = schedule_action(action_id)
        sent = {"id": action.id, "value_type": action.value_type, "rule": value_rule(action)}
        rule = js_run(schedule_js, f"process.stdout.write(JSON.stringify(m.valueRule({json.dumps(sent)}, {json.dumps(device)}, {json.dumps(overview)})));")
        assert {key: rule[key] for key in ("min", "max")} == bounds, action_id
        assert rule["type"] == value_rule(action)["type"], action_id


def test_a_repeats_numbers_are_checked_by_the_bounds_the_parser_keeps():
    from datetime import datetime

    from ems.schedule_recurrence import ScheduleTimeError, VALUE_RULES, _repeat

    for name, payload in (
        ("interval", lambda value: {"freq": "daily", "interval": value}),
        ("count", lambda value: {"freq": "daily", "count": value}),
        ("month_day", lambda value: {"freq": "monthly", "by_month_day": [value]}),
    ):
        for value in (0, 1, 2, 30, 31, 32, 365, 366, 367, 999, 1000, 1001):
            try:
                _repeat(payload(value), datetime(2026, 1, 1, 8, 0))
                refused = False
            except ScheduleTimeError:
                refused = True
            assert refused == (value_rules.problem_of(VALUE_RULES[name], value) is not None), (name, value)


def test_a_mapping_sources_numbers_are_checked_by_the_bounds_the_parser_keeps():
    from mqtt_mapping.config import SOURCE_VALUE_RULES, _Parser

    def refused(key, value):
        parser = _Parser(broker_refs=None)
        parser.source({"topic": "home/meter", "format": "number", key: value}, "s")
        return any(issue["path"] == f"s.{key}" for issue in parser.issues)

    samples = {
        "factor": (-1_000_001, -1_000_000, -0.5, 0, 0.5, 1, 1_000_000, 1_000_001),
        "max_age_seconds": (9, 10, 60, 60.5, 900, 901),
    }
    disagreements = [
        (key, value)
        for key, values in samples.items()
        for value in values
        if refused(key, value) != (value_rules.problem_of(SOURCE_VALUE_RULES[key], value) is not None)
    ]
    assert disagreements == []


def _loader_choices():
    """What the EMS reads for each catalogue choice it reads from a closed set: the authority each one is paired with."""

    import logging

    from admin import auto_update
    from ems import config as cfg, winter_policies
    from ems.zendure_mqtt.payload_values import PAYLOAD_FORMATS

    return {
        "config_upgrade.on_startup": cfg.CONFIG_UPGRADE_STARTUP_MODES,
        "config_upgrade.backup_failure_policy": cfg.CONFIG_UPGRADE_BACKUP_FAILURE_POLICIES,
        "diagnostics.log_level": [name.lower() for name in logging.getLevelNamesMapping()],
        "system.output_control.filter_method": ["median_ema"],
        "grid_meter.type": config_catalog.grid_meter_types(),
        "grid_meter.mqtt.payload_format": PAYLOAD_FORMATS,
        "devices[].winter_policy": winter_policies.device_policy_options(),
        "devices[].link_scope": cfg.DEVICE_LINK_SCOPES,
        "winter.policies.pv_battery": winter_policies.policy_names_for(winter_policies.PV_BATTERY),
        "winter.policies.battery_only": winter_policies.policy_names_for(winter_policies.BATTERY_ONLY),
        "storage.frost_trace_location": frost_recorder.LOCATIONS,
        "dashboard.animation_mode": cfg.DASHBOARD_ANIMATION_MODES,
        "influxdb.mode": cfg.INFLUXDB_MODES,
        "auto_update.channel": auto_update.CHANNELS,
        "auto_update.stable_releases": auto_update.STABLE_RELEASES,
        "auto_update.frequency": tuple(auto_update.FREQUENCY_DAYS),
        "auto_update.day": auto_update.WEEKDAYS,
    }


def test_every_closed_choice_takes_exactly_what_the_ems_reads():
    loader = _loader_choices()
    choices = [field for field in _catalog_fields() if value_rules.kind_of(field) == "choice" and not field.get("open_choices")]

    assert sorted(field["path"] for field in choices) == sorted(loader)
    for field in choices:
        taken = {*field.get("options", ()), *field.get("accepted", ())}
        assert taken == {str(value) for value in loader[field["path"]]}, field["path"]


def test_an_open_choice_takes_a_bucket_name_no_form_offers():
    field = next(item for item in _catalog_fields() if item["path"] == "influxdb.query_profiles[].bucket")

    assert value_rules.problem_of(field, "30m") is None
    assert js_run(VALUE_RULES_JS, f"process.stdout.write(JSON.stringify(m.problemOf({json.dumps(field)}, '30m')));") is None


def _template_values(path, template):
    from ems.config_mutation import _MISSING, get_config_path

    if "[]" not in path:
        value = get_config_path(template, path)
        return [] if value is _MISSING or value is None else [value]
    head, tail = path.split("[].", 1)
    items = get_config_path(template, head)
    values = [get_config_path(item, tail) for item in (items if isinstance(items, list) else []) if isinstance(item, dict)]
    return [value for value in values if value is not _MISSING and value is not None]


def test_every_shipped_value_fits_its_fields_rule():
    template = json.loads(config_catalog.render_default_template())
    misfits = [
        (field["path"], value)
        for field in _catalog_fields()
        for value in [*([field["default"]] if field.get("default") is not None else []), *_template_values(field["path"], template)]
        if value_rules.problem_of(field, value) is not None
    ]

    assert misfits == []


def test_the_writers_trim_only_the_blanks_the_check_trims():
    from ems.config_mutation import INVALID, SET, ConfigChange, resolve_change

    port = next(field for field in _catalog_fields() if field["path"] == "dashboard.port")

    assert resolve_change(port, ConfigChange("dashboard.port", "\u30005"))[0] == INVALID
    assert resolve_change(port, ConfigChange("dashboard.port", "\u3000"))[0] == INVALID
    assert resolve_change(port, ConfigChange("dashboard.port", " 8080\u00a0")) == (SET, 8080)
    assert runtime_commands.means_device_maximum("\u3000") is False
    assert runtime_commands.means_device_maximum(" max\u00a0") is True
    with pytest.raises(runtime_commands.RuntimeWriteError, match="whole number"):
        runtime_commands.validate_command("system", "max-power", "\u3000")
    assert runtime_commands.validate_section_values("forecast", {"nominatim_url": " https://n.example/s\u00a0"}) == {
        "nominatim_url": "https://n.example/s"
    }
    assert runtime_commands.validate_section_values("forecast", {"nominatim_url": "\u00a0"}) == {"nominatim_url": None}
    with pytest.raises(runtime_commands.RuntimeWriteError, match="http"):
        runtime_commands.validate_section_values("forecast", {"nominatim_url": "\u3000https://n.example/s"})


def test_a_postal_code_server_held_in_the_config_is_checked_as_the_runtime_writer_checks_it():
    from ems.config_mutation import INVALID, SET, ConfigChange, resolve_change

    field = next(item for item in _catalog_fields() if item["path"] == "forecast.nominatim_url")

    assert resolve_change(field, ConfigChange("forecast.nominatim_url", "nominatim.local/search"))[0] == INVALID
    assert resolve_change(field, ConfigChange("forecast.nominatim_url", " https://n.example/s ")) == (SET, "https://n.example/s")
    with pytest.raises(runtime_commands.RuntimeWriteError, match="http"):
        runtime_commands.validate_section_values("forecast", {"nominatim_url": "nominatim.local/search"})


def _shipped_values():
    template = json.loads(config_catalog.render_default_template())
    for field in _catalog_fields():
        defaults = [field["default"]] if field.get("default") is not None else []
        for value in [*defaults, *_template_values(field["path"], template)]:
            yield field, value


def test_every_field_writes_its_shipped_values_through_its_own_writer():
    """Each default and template value goes through the writer an Admin save uses and is stored as the one check reads it.

    An empty one is no value: the writer clears the key, or keeps a stored credential.
    """

    from ems.config_mutation import CLEAR, KEEP, SET, ConfigChange, resolve_change

    refused = []
    checked = 0
    for field, value in _shipped_values():
        answer = resolve_change(field, ConfigChange(field["path"], value))
        if value_rules.is_empty(value):
            expected = (KEEP, None) if config_catalog.is_secret_catalog_field(field) else (CLEAR, None)
        else:
            expected = (SET, value_rules.check(field, value).value)
        if answer != expected:
            refused.append((field["path"], value, answer))
        checked += 1

    assert refused == []
    assert checked >= 300


def test_the_browser_takes_every_shipped_value_as_the_server_does():
    rule_keys = ("path", "type", "min", "max", "nonzero", "options", "accepted", "open_choices", "required")
    shipped = [
        {"rule": {key: field[key] for key in rule_keys if key in field}, "raw": value} for field, value in _shipped_values()
    ]
    browser = js_run(
        VALUE_RULES_JS,
        f"process.stdout.write(JSON.stringify({json.dumps(shipped)}.map((c) => m.checkValue(c.rule, c.raw))));",
    )

    mismatches = [
        (case["rule"]["path"], case["raw"], answer)
        for case, answer in zip(shipped, browser, strict=True)
        if not _agrees(answer, json.loads(json.dumps(_expected(value_rules.check(case["rule"], case["raw"]).value, None))))
    ]
    assert mismatches == []


def test_every_operating_value_takes_its_seeded_default_through_its_writer():
    """The runtime state a new installation starts with can be written back value by value, unchanged."""

    from ems import runtime_devices, runtime_state
    from ems.config import section_at

    seeded = runtime_state.build_runtime_defaults([])
    template = json.loads(config_catalog.render_default_template())
    changed = []
    for name, fields in runtime_commands.SECTION_FIELDS.items():
        held = section_at(seeded, name) or {}
        payload = {key: held[key] for key in fields if key in held}
        if runtime_commands.validate_section_values(name, payload) != payload:
            changed.append((name, payload))
    system = {key: seeded["system"][key] for key in runtime_commands.SYSTEM_FIELDS if key in seeded["system"]}
    if runtime_commands.validate_system_values(system) != system:
        changed.append(("system", system))
    for entry in template["devices"]:
        seed = runtime_devices.device_seed(entry, template["system"]["max_device_power"])
        payload = {key: seed[key] for key in runtime_commands.WRITABLE_DEVICE_FIELDS if key in seed}
        if runtime_commands.validate_device_values(entry["name"], payload) != payload:
            changed.append((entry["name"], payload))

    assert changed == []
    assert len(system) >= 5


def _samples(field):
    """Values a field's rule takes by its own terms: its bounds, every choice, a value of each other kind."""

    kind = value_rules.kind_of(field)
    low, high = field.get("min"), field.get("max")
    if kind in ("integer", "number"):
        values = [value for value in (low, high) if value is not None] or [1]
        values += [] if low is None or high is None else [(low + high) // 2 if kind == "integer" else (low + high) / 2]
        return [value for value in values if not (field.get("nonzero") and value == 0)] or [1]
    if kind == "boolean":
        return [True, False]
    if kind == "choice":
        return [*field.get("options", []), *field.get("accepted", [])]
    if kind == "time":
        return ["06:30"]
    if kind == "month_list":
        return [[low or 1, high or 12]]
    if kind == "integer_list":
        return [[low if low is not None else 1]]
    if kind == "string_list":
        return [["first", "second"]]
    if kind == "web_address":
        return ["https://n.example/search"]
    if kind == "time_zone":
        return ["Europe/Berlin", "UTC"]
    return ["a value"]


def test_every_field_writes_a_value_of_each_kind_its_rule_takes():
    """Fields without a shipped value as well: their bounds, every choice, a value of every other kind."""

    from ems.config_mutation import SET, ConfigChange, resolve_change

    cases = [(field, value) for field in _catalog_fields() for value in _samples(field)]
    refused = [
        (field["path"], value, answer)
        for field, value in cases
        if (answer := resolve_change(field, ConfigChange(field["path"], value))) != (SET, value_rules.check(field, value).value)
        or value_rules.check(field, value).problem is not None
    ]

    assert refused == []
    assert len(cases) >= 400


_RUNTIME_SAMPLES = {
    "bool": lambda rule: [True, False],
    "int": lambda rule: [rule[0], rule[1], (rule[0] + rule[1]) // 2],
    "float": lambda rule: [float(rule[0]), float(rule[1]), (rule[0] + rule[1]) / 2],
    "enum": lambda rule: list(rule),
    "setting": lambda rule: list(rule),
    "coordinate": lambda rule: [-rule, rule, None],
    "name_or_none": lambda rule: ["Home", None],
    "url_or_none": lambda rule: ["https://n.example/search", None],
    "month_list": lambda rule: [[11, 12, 1]],
    "time": lambda rule: ["06:30"],
    "int_or_max": lambda rule: [rule[0], rule[1]],
}


def test_every_operating_value_writes_each_value_its_rule_takes():
    """Every runtime field, the per-device ones included, takes its bounds and every choice unchanged."""

    changed = []
    written = 0
    for name, (value_type, rule) in runtime_commands.SYSTEM_FIELDS.items():
        for value in _RUNTIME_SAMPLES[value_type](rule):
            if runtime_commands.validate_system_values({name: value}) != {name: value}:
                changed.append(("system", name, value))
            written += 1
    for section, fields in runtime_commands.SECTION_FIELDS.items():
        for name, (value_type, rule) in fields.items():
            for value in _RUNTIME_SAMPLES[value_type](rule):
                if runtime_commands.validate_section_values(section, {name: value}) != {name: value}:
                    changed.append((section, name, value))
                written += 1
    for name, (value_type, rule) in runtime_commands.WRITABLE_DEVICE_FIELDS.items():
        for value in _RUNTIME_SAMPLES[value_type](rule):
            if runtime_commands.validate_device_values("WR1", {name: value}) != {name: value}:
                changed.append(("devices", name, value))
            written += 1

    assert changed == []
    assert written >= 250


RULE_KEYS = ("type", "min", "max", "nonzero", "options", "accepted", "open_choices", "required")


def test_the_admin_serves_its_browser_each_fields_rule_as_the_catalogue_holds_it():
    """Maintenance's feature and hardware sections and the Guided Setup's sections alike."""

    from admin.maintenance_config import _catalog
    from admin.setup_config import build_setup_catalog

    source = {field["path"]: field for field in _catalog_fields()}
    served = _catalog()
    fields = [field for section in served["feature_sections"] for field in section["fields"]]
    fields += [field for section in served["hardware_sections"] for field in section.get("fields", []) if field.get("path") in source]
    setup = [field for section in build_setup_catalog()["sections"] for field in section.get("fields", []) if field.get("path") in source]
    assert len(setup) >= 20
    fields += setup
    differ = [
        (field["path"], key)
        for field in fields
        for key in RULE_KEYS
        if field.get(key) != source[field["path"]].get(key)
    ]

    assert differ == []
    assert len(fields) >= 100
    assert any(field.get("accepted") for field in fields)


def test_the_admin_serves_a_time_zone_field_the_zones_the_save_takes():
    from admin.maintenance_config import _catalog
    from ems.time_zone import zone_choices

    field = next(item for section in _catalog()["feature_sections"] for item in section["fields"] if item["path"] == "system.timezone")

    assert field["zones"] == zone_choices()
    assert value_rules.problem_of(field, "Europe/Berlin") is None
    assert value_rules.problem_of(field, "localtime") is not None

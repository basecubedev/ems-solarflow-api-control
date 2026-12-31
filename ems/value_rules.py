# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""One check for a value an operator enters: its type, its range and its choices.

Every writer of an operator's value asks it: the Admin console's settings and
device values (:mod:`ems.config_mutation`), the operating values the
dashboard, the Admin console, ``emsctl set`` and the scheduler write
(:mod:`ems.runtime_commands`), and ``emsctl config init``. The front ends run
the same rules while a value is typed (``frontend/shared/lib/valueRules.js``),
so a field shows what is wrong before a save is refused for it;
``tests/test_value_rules.py`` walks one table of cases through both.

A rule is a mapping with a ``type`` and, where they apply, ``min``, ``max``,
``nonzero``, ``options``, ``accepted`` and ``required``: a settings-catalogue field and a
runtime field spec are rules as they stand. ``options`` are the choices a form
offers; ``accepted``, where a field has it, are the values it takes besides,
such as a grid meter's type that discovery writes and no form offers;
``open_choices`` makes the options suggestions only, as for an InfluxDB
bucket's name, any of which the EMS reads. The runtime tables' own words for a type
(``bool``, ``int``, ``float``, ``enum``) and the catalogue's ``select`` name
the same kinds. A type the check does not know, such as a text or a path, is
taken as text, which only ``required`` restricts.

An empty value (``None``, or text of blanks) is no value: it checks clean
unless the rule is ``required``, and what it means, a default or no change,
is the caller's. A list of nothing is a value, refused only where the rule
is ``required``. Import-side-effect-free.
"""

import math
import re
from dataclasses import dataclass, field as dataclass_field

from ems.time_zone import zone_name

TRUE_WORDS = frozenset({"on", "true", "1", "yes", "enabled"})
FALSE_WORDS = frozenset({"off", "false", "0", "no", "disabled"})

KIND_ALIASES = {
    "bool": "boolean",
    "toggle": "boolean",
    "int": "integer",
    "float": "number",
    "enum": "choice",
    "select": "choice",
    "url_or_none": "web_address",
}
KINDS = frozenset(
    {
        "boolean",
        "integer",
        "number",
        "choice",
        "time",
        "month_list",
        "integer_list",
        "string_list",
        "web_address",
        "time_zone",
        "text",
    }
)
MONTH_RANGE = (1, 12)
LARGEST_WHOLE_NUMBER = 2**53 - 1
LONGEST_WEB_ADDRESS = 256
_WEB_SCHEME = re.compile(r"https?://", re.IGNORECASE | re.ASCII)
_UNSAFE_IN_ADDRESS = re.compile(r"[\x00-\x20\x7f]")
_AUTHORITY_END = re.compile(r"[/\\?#]")
_AUTHORITY = re.compile(r"(?:\[[0-9A-Fa-f:.]+\]|[^:\[\]@]+)(?::([0-9]{1,5}))?")
LARGEST_PORT = 65535

CONNECTION_RULES = {
    "port": {"type": "integer", "min": 1, "max": 65535},
    "modbus_unit_id": {"type": "integer", "min": 0, "max": 255},
    "pulse_node_id": {"type": "integer", "min": 1, "max": 255},
    "opendtu_max_age_seconds": {"type": "integer", "min": 5, "max": 3600},
}
"""How a device is reached, as config loading bounds it: the rules the Admin console's own connection fields check by."""

_INTEGER_TEXT = re.compile(r"[+-]?[0-9]+")
_NUMBER_TEXT = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_TIME_TEXT = re.compile(r"([0-9]{1,2}):([0-9]{2})")
BLANKS = " \t\n\r\x0b\x0c\u00a0"
"""The blanks a value is trimmed of and a list is split at; the browser copy trims exactly these."""
LONGEST_NUMBER_TEXT = 32
"""The most characters a number's text may have; a longer one is no number, in Python and in the browser alike."""
_LIST_SEPARATORS = re.compile(r"[,;" + re.escape(BLANKS) + r"]+")


@dataclass(frozen=True)
class Problem:
    """Why a value does not fit its rule: a stable ``code`` and what the text names."""

    code: str
    params: dict = dataclass_field(default_factory=dict)

    def text(self):
        """The English sentence ending a subject, such as ``must be a number``."""

        return problem_text(self)


@dataclass(frozen=True)
class Checked:
    """A value as its rule reads it, or the problem that keeps it from being one."""

    value: object = None
    problem: Problem | None = None


def kind_of(rule):
    """The check's kind for ``rule``'s type; an unknown type is text."""

    kind = str((rule or {}).get("type") or "text")
    kind = KIND_ALIASES.get(kind, kind)
    return kind if kind in KINDS else "text"


def is_empty(raw):
    """Whether ``raw`` is no value: ``None`` or blank text. An empty list is a value, a list of nothing."""

    return raw is None or (isinstance(raw, str) and not trimmed(raw))


def check(rule, raw):
    """``raw`` read by ``rule``: the value in the type the rule names, or the problem."""

    rule = rule or {}
    if is_empty(raw):
        return Checked(None, Problem("required") if rule.get("required") else None)
    kind = kind_of(rule)
    checked = _READERS[kind](rule, raw)
    if checked.problem is None and checked.value == [] and rule.get("required"):
        return Checked(checked.value, Problem("required"))
    return checked


def kind_problem(rule):
    """The problem naming what ``rule`` takes, for a value it cannot leave empty."""

    rule = rule or {}
    kind = kind_of(rule)
    if kind == "choice":
        return Problem("choice", {"options": [str(option) for option in rule.get("options") or ()]})
    if kind == "month_list":
        low, high = _bounds(rule)
        return Problem("month_list", {"min": MONTH_RANGE[0] if low is None else low, "max": MONTH_RANGE[1] if high is None else high})
    if kind == "text":
        return Problem("required")
    return Problem(kind)


def problem_of(rule, raw):
    """The problem ``raw`` has under ``rule``, or ``None``."""

    return check(rule, raw).problem


def problem_text(problem):
    """The English text for ``problem``; it follows the subject it is about."""

    params = problem.params
    code = problem.code
    if code == "range":
        low, high = params.get("min"), params.get("max")
        if low is not None and high is not None:
            return f"must be between {_shown(low)} and {_shown(high)}"
        if low is not None:
            return f"must be at least {_shown(low)}"
        return f"must be at most {_shown(high)}"
    if code == "choice":
        return "must be one of: " + ", ".join(str(option) for option in params.get("options", ()))
    if code == "month_list":
        low, high = params.get("min", MONTH_RANGE[0]), params.get("max", MONTH_RANGE[1])
        return f"must list months from {_shown(low)} to {_shown(high)}"
    return _TEXTS[code]


PROBLEM_CODES = frozenset(
    {
        "required",
        "boolean",
        "number",
        "integer",
        "too_large",
        "range",
        "nonzero",
        "choice",
        "time",
        "month_list",
        "integer_list",
        "string_list",
        "web_address",
        "time_zone",
    }
)

_TEXTS = {
    "required": "must not be empty",
    "boolean": "must be on or off",
    "number": "must be a number",
    "integer": "must be a whole number",
    "too_large": "is too large",
    "nonzero": "must not be 0",
    "time": "must be a time of day as HH:MM",
    "integer_list": "must be a list of whole numbers",
    "string_list": "must be a list of texts",
    "web_address": "must be an http(s) address with a host and no user name or password",
    "time_zone": "must be a time zone such as Europe/Berlin",
}


def _shown(number):
    if isinstance(number, float) and number.is_integer():
        return str(int(number))
    return str(number)


def _bounds(rule):
    low, high = rule.get("min"), rule.get("max")
    return (low if _is_number(low) else None), (high if _is_number(high) else None)


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _range_problem(rule, number):
    low, high = _bounds(rule)
    if (low is not None and number < low) or (high is not None and number > high):
        return Problem("range", {"min": low, "max": high})
    return None


def _read_number(raw):
    """A finite number from a number or its text, a whole one as it stands, or ``None``."""

    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, float):
        return raw if math.isfinite(raw) else None
    if not isinstance(raw, str):
        return None
    text = trimmed(raw)
    if len(text) > LONGEST_NUMBER_TEXT:
        return None
    if _INTEGER_TEXT.fullmatch(text):
        return int(text)
    if not _NUMBER_TEXT.fullmatch(text):
        return None
    number = float(text)
    return number if math.isfinite(number) else None


def _read_integer(raw):
    """A whole number from an integer, a whole float or its text, or ``None``."""

    number = _read_number(raw)
    if isinstance(raw, str) and not _INTEGER_TEXT.fullmatch(trimmed(raw)):
        return None
    return int(number) if _is_whole(number) else None


def _is_whole(number):
    return isinstance(number, int) and not isinstance(number, bool) or isinstance(number, float) and number.is_integer()


def _boolean(rule, raw):
    if isinstance(raw, bool):
        return Checked(raw)
    if _is_number(raw) and raw in (0, 1):
        return Checked(bool(raw))
    if isinstance(raw, str):
        word = trimmed(raw).lower()
        if word in TRUE_WORDS:
            return Checked(True)
        if word in FALSE_WORDS:
            return Checked(False)
    return Checked(raw, Problem("boolean"))


def _integer(rule, raw):
    number = _read_integer(raw)
    if number is None:
        return Checked(raw, Problem("integer"))
    return _bounded(rule, raw, number)


def _number(rule, raw):
    number = _read_number(raw)
    if number is None:
        return Checked(raw, Problem("number"))
    return _bounded(rule, raw, number)


def _bounded(rule, raw, number):
    """A read number within its range; past it the range is named, a whole number no browser counts exactly is too large."""

    if _is_whole(number) and abs(number) <= LARGEST_WHOLE_NUMBER:
        number = int(number)
    problem = _range_problem(rule, number)
    if problem:
        return Checked(number, problem)
    if rule.get("nonzero") and number == 0:
        return Checked(number, Problem("nonzero"))
    if _is_whole(number) and abs(number) > LARGEST_WHOLE_NUMBER:
        return Checked(raw, Problem("too_large"))
    return Checked(number)


def _choice(rule, raw):
    if rule.get("open_choices"):
        return Checked(trimmed(raw) if isinstance(raw, str) else raw)
    options = [str(option) for option in rule.get("options") or ()]
    accepted = options + [str(option) for option in rule.get("accepted") or () if str(option) not in options]
    if not accepted:
        return Checked(trimmed(raw) if isinstance(raw, str) else raw)
    text = trimmed(raw).lower() if isinstance(raw, str) else None
    for option in accepted:
        if text is not None and option.lower() == text:
            return Checked(option)
    return Checked(raw, Problem("choice", {"options": options}))


def _time(rule, raw):
    match = _TIME_TEXT.fullmatch(trimmed(raw)) if isinstance(raw, str) else None
    if match and int(match.group(1)) <= 23 and int(match.group(2)) <= 59:
        return Checked(f"{int(match.group(1)):02d}:{match.group(2)}")
    return Checked(raw, Problem("time"))


def _items(raw):
    if isinstance(raw, str):
        return [part for part in _LIST_SEPARATORS.split(trimmed(raw)) if part]
    if isinstance(raw, (list, tuple)):
        return list(raw)
    return None


def _month_list(rule, raw):
    low, high = _bounds(rule)
    low = MONTH_RANGE[0] if low is None else low
    high = MONTH_RANGE[1] if high is None else high
    problem = Problem("month_list", {"min": low, "max": high})
    items = _items(raw)
    if items is None:
        return Checked(raw, problem)
    months = []
    for item in items:
        month = _read_integer(item)
        if month is None or abs(month) > LARGEST_WHOLE_NUMBER or month < low or month > high:
            return Checked(raw, problem)
        if month not in months:
            months.append(month)
    return Checked(months)


def _integer_list(rule, raw):
    items = _items(raw)
    if items is None:
        return Checked(raw, Problem("integer_list"))
    numbers = []
    for item in items:
        number = _read_integer(item)
        if number is None or abs(number) > LARGEST_WHOLE_NUMBER:
            return Checked(raw, Problem("integer_list"))
        problem = _range_problem(rule, number)
        if problem:
            return Checked(raw, problem)
        numbers.append(number)
    return Checked(numbers)


def _string_list(rule, raw):
    if isinstance(raw, str):
        return Checked([trimmed(part) for part in raw.split(",") if trimmed(part)])
    if isinstance(raw, (list, tuple)) and all(isinstance(item, str) for item in raw):
        return Checked([trimmed(item) for item in raw if trimmed(item)])
    return Checked(raw, Problem("string_list"))


def web_address(raw):
    """``raw`` trimmed when it is a web address a page may open, else ``None``.

    ``http://`` or ``https://`` in any case, then a host, an optional port, and no user
    name or password before the host; no blank or control character inside,
    at most ``LONGEST_WEB_ADDRESS`` characters, counted in UTF-16 units as a
    browser counts them. The flow's links, the device links and every
    ``web_address`` field are read by it.
    """

    if not isinstance(raw, str):
        return None
    text = trimmed(raw)
    scheme = _WEB_SCHEME.match(text)
    if scheme is None or len(text.encode("utf-16-le", "surrogatepass")) // 2 > LONGEST_WEB_ADDRESS or _UNSAFE_IN_ADDRESS.search(text):
        return None
    authority = _AUTHORITY.fullmatch(_AUTHORITY_END.split(text[scheme.end() :], maxsplit=1)[0])
    return text if authority and int(authority.group(1) or 0) <= LARGEST_PORT else None


def _web_address(rule, raw):
    text = web_address(raw)
    return Checked(raw, Problem("web_address")) if text is None else Checked(text)


def _time_zone(rule, raw):
    name = zone_name(trimmed(raw)) if isinstance(raw, str) else None
    zones = rule.get("zones")
    if name and (zones is None or name in zones):
        return Checked(name)
    return Checked(raw, Problem("time_zone"))


def _text(rule, raw):
    return Checked(trimmed(raw) if isinstance(raw, str) else raw)


def trimmed(text):
    """``text`` without the ``BLANKS`` at its ends: how every writer trims a value before it reads it."""

    return text.strip(BLANKS)


_READERS = {
    "boolean": _boolean,
    "integer": _integer,
    "number": _number,
    "choice": _choice,
    "time": _time,
    "month_list": _month_list,
    "integer_list": _integer_list,
    "string_list": _string_list,
    "web_address": _web_address,
    "time_zone": _time_zone,
    "text": _text,
}

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The ``diagnostics`` section: what the EMS logs and what it records for a support bundle.

``log_level``, ``log_buffer_lines`` and ``log_redaction`` are installation
values, read at each start; releases before this one kept them in
``system`` and ``dashboard`` (``MOVED_KEYS``). A config that still names one
there is read as if it named it here, and the start and the config upgrade
move it (``rewrite_diagnostics_keys``). ``frost_recorder`` and
``frost_recorder_location`` are operating values (ems.frost_recorder), kept
in the runtime state like every other.

Import-side-effect-free.
"""

import copy
import json

SECTION = "diagnostics"
MOVED_KEYS = (
    ("system", "log_level"),
    ("dashboard", "log_buffer_lines"),
    ("dashboard", "log_redaction"),
)


def rewrite_diagnostics_keys(config):
    """``config`` with every key ``MOVED_KEYS`` names moved into ``diagnostics``, and one line per move.

    A value ``diagnostics`` already holds stays, and the older key goes. A
    config that names none comes back unchanged, with no lines.
    """

    if not isinstance(config, dict):
        return config, []
    rewritten = copy.deepcopy(config)
    changes = []
    for section_name, name in MOVED_KEYS:
        section = rewritten.get(section_name)
        if not isinstance(section, dict) or name not in section:
            continue
        value = section.pop(name)
        diagnostics = rewritten.get(SECTION)
        if not isinstance(diagnostics, dict):
            diagnostics = rewritten[SECTION] = {}
        old = f"{section_name}.{name}"
        new = f"{SECTION}.{name}"
        if name in diagnostics:
            changes.append(f"{old} removed; {new} kept")
            continue
        diagnostics[name] = value
        changes.append(f"{old} -> {new} ({json.dumps(value)})")
    return rewritten, changes


def legacy_value(config, name):
    """A log setting ``config`` still holds where an older release kept it, and that key.

    ``name`` is the setting's ``diagnostics`` path. The EMS runs that value
    until the start or a config upgrade moves it (``rewrite_diagnostics_keys``);
    ``(None, None)`` where ``diagnostics`` holds the setting itself or no older
    key does.
    """

    section, _, key = str(name).partition(".")
    if section != SECTION or not isinstance(config, dict):
        return None, None
    own = config.get(SECTION)
    if isinstance(own, dict) and key in own:
        return None, None
    for section_name, moved in MOVED_KEYS:
        older = config.get(section_name)
        if moved == key and isinstance(older, dict) and key in older:
            return older[key], f"{section_name}.{key}"
    return None, None

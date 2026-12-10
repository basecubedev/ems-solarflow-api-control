# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Where the EMS writes: one place per write target, set in ``config.json``'s ``storage`` section.

docs/technical/storage.md. Every target has a kind. ``live`` files are
rewritten every cycle and may live in RAM: a reboot loses nothing the running
EMS does not write again within a cycle. ``history`` is the dashboard's
history and daily energy statistics, which a reboot loses where they live in
RAM. ``state`` is what the operator and the EMS set and must survive a
reboot. ``trace`` is a record kept for a support bundle, which may live in
RAM, where a reboot loses it.

A path is as written; a relative one is resolved against the installation.
Releases before this one kept three of them in other sections
(``system.runtime_state_path``, ``dashboard.database_path``,
``battery_full_charge_assist.state_database_path``). A config that still names
one there is read as if it named it here, and the config upgrade moves it
(rewrite_storage_keys). Import-side-effect-free.
"""

import copy
import json
import os
import stat
from dataclasses import dataclass

STORAGE_SECTION = "storage"
LIVE = "live"
HISTORY = "history"
STATE = "state"
TRACE = "trace"
VOLATILE_FILESYSTEMS = frozenset({"tmpfs", "ramfs"})
LIVE_DIR_NAME = "live"
MOUNTINFO = "/proc/self/mountinfo"
MEMINFO = "/proc/meminfo"
RAM_DISK_SHARE_LIMIT = 0.25
RAM_DISK_FULL_SHARE = 0.8
LOW_MEMORY_SHARE = 0.1
LOW_MEMORY_MB = 150


@dataclass(frozen=True)
class StorageTarget:
    """One write target: its key in ``storage``, its kind, its default, the key an older release kept it under, the files it holds and what a reboot in RAM loses."""

    key: str
    label: str
    kind: str
    default: str | None
    legacy: tuple
    files: tuple
    loss: str


TARGETS = (
    StorageTarget(
        "live_dir",
        "Live files",
        LIVE,
        None,
        (),
        ("control-status.json", "zendure-mqtt-status.json", "forecast-status.json"),
        "nothing: the running EMS writes them again, the forecast's once it has issued one",
    ),
    StorageTarget(
        "runtime_state_path",
        "Runtime state",
        STATE,
        None,
        ("system", "runtime_state_path"),
        ("runtime-state.json", "runtime-state.json.last-good", "schedules.json", "pv-input-watch.json"),
        "the operating values, the schedules and the PV input hints",
    ),
    StorageTarget(
        "history_database_path",
        "Dashboard history",
        HISTORY,
        "data/ems_dashboard.sqlite",
        ("dashboard", "database_path"),
        ("ems_dashboard.sqlite",),
        "the dashboard history and the daily energy statistics",
    ),
    StorageTarget(
        "state_database_path",
        "EMS state database",
        STATE,
        "data/ems_state.sqlite",
        ("battery_full_charge_assist", "state_database_path"),
        ("ems_state.sqlite",),
        "the winter step and the full-charge assist progress",
    ),
    StorageTarget(
        "frost_trace_dir",
        "Frost trace",
        TRACE,
        None,
        (),
        ("frost-trace.jsonl", "frost-trace.1.jsonl"),
        "the frost trace",
    ),
)
TARGET = {target.key: target for target in TARGETS}
DIRECTORY_TARGETS = frozenset({"live_dir", "frost_trace_dir"})
DATABASE_SUFFIXES = ("-wal", "-shm", "-journal")
FROST_TRACE_LOCATION = "frost_trace_location"
MOVED_SETTINGS = ((("diagnostics", "frost_recorder_location"), FROST_TRACE_LOCATION),)


def configured(config, key):
    """The path ``config`` names for a target, as written; None where it names none.

    Its ``storage`` entry, else the one an older release kept in another
    section.
    """

    target = TARGET[key]
    for section_name, name in ((STORAGE_SECTION, key), *([target.legacy] if target.legacy else [])):
        section = config.get(section_name) if isinstance(config, dict) else None
        value = section.get(name) if isinstance(section, dict) else None
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def setting(config, key):
    """A choice ``storage`` holds under ``key``, such as ``frost_trace_location``, trimmed; ``None`` where it holds none."""

    section = config.get(STORAGE_SECTION) if isinstance(config, dict) else None
    value = section.get(key) if isinstance(section, dict) else None
    return value.strip() if isinstance(value, str) and value.strip() else None


def written_targets(config):
    """The targets ``config`` has the EMS write: every one, the dashboard history only while the dashboard is on.

    The dashboard's switch read as the EMS start reads it (ems.config.safe_bool).
    """

    from ems.config import safe_bool

    dashboard = config.get("dashboard") if isinstance(config, dict) else None
    enabled = safe_bool(dashboard.get("enabled", True), False) if isinstance(dashboard, dict) else True
    return [target.key for target in TARGETS if target.key != "history_database_path" or enabled]


def path_setting(config, key):
    """The path a target runs, as written: the one ``config`` names, else its default."""

    return configured(config, key) or TARGET[key].default


def resolved(path, base_dir):
    """``path`` as written, a relative one joined to ``base_dir``."""

    path = os.fspath(path)
    return path if os.path.isabs(path) else os.path.join(os.fspath(base_dir), path)


def live_dir(config, runtime_state_path, base_dir):
    """The directory the live files are written to.

    ``storage.live_dir``, else ``live/`` beside the runtime state, so every
    reader that finds the runtime state also finds them, and one RAM mount
    there takes all of them.
    """

    named = configured(config, "live_dir")
    if named:
        return resolved(named, base_dir)
    return os.path.join(os.path.dirname(os.path.abspath(os.fspath(runtime_state_path))), LIVE_DIR_NAME)


def live_dir_in_data(value):
    """Whether a ``storage.live_dir`` value is empty or a relative path inside ``data/``.

    Only there do the Admin console's mount and a Docker EMS reach the live
    files as the EMS writes them; anywhere else they stay out of the Admin's
    reach, and under Docker inside the EMS container.
    """

    if value is None or (isinstance(value, str) and not value.strip()):
        return True
    if not isinstance(value, str) or value.strip().startswith("/"):
        return False
    parts = [part for part in value.strip().replace("\\", "/").split("/") if part not in ("", ".")]
    return bool(parts) and parts[0] == "data" and ".." not in parts


def rewrite_storage_keys(config):
    """``config`` with every path an older release kept in another section moved into ``storage``, and one line per move.

    A path ``storage`` already names stays, and the older key goes. The same
    holds for the choices of ``MOVED_SETTINGS``: the frost trace's place,
    which builds of main before this one kept as ``diagnostics.frost_recorder_location``.
    A config that names none comes back unchanged, with no lines.
    """

    if not isinstance(config, dict):
        return config, []
    rewritten = copy.deepcopy(config)
    changes = []
    for target in TARGETS:
        if not target.legacy:
            continue
        section_name, name = target.legacy
        section = rewritten.get(section_name)
        if not isinstance(section, dict) or name not in section:
            continue
        value = section.pop(name)
        storage = rewritten.get(STORAGE_SECTION)
        if not isinstance(storage, dict):
            storage = rewritten[STORAGE_SECTION] = {}
        old = f"{section_name}.{name}"
        new = f"{STORAGE_SECTION}.{target.key}"
        if isinstance(storage.get(target.key), str) and storage[target.key].strip():
            changes.append(f"{old} removed; {new} kept")
        elif isinstance(value, str) and value.strip():
            storage[target.key] = value
            changes.append(f"{old} -> {new} ({json.dumps(value)})")
        else:
            changes.append(f"{old} removed")
    for (section_name, name), key in MOVED_SETTINGS:
        section = rewritten.get(section_name)
        if not isinstance(section, dict) or name not in section:
            continue
        value = section.pop(name)
        storage = rewritten.get(STORAGE_SECTION)
        if not isinstance(storage, dict):
            storage = rewritten[STORAGE_SECTION] = {}
        old = f"{section_name}.{name}"
        new = f"{STORAGE_SECTION}.{key}"
        if setting(rewritten, key):
            changes.append(f"{old} removed; {new} kept")
        elif isinstance(value, str) and value.strip():
            storage[key] = value.strip()
            changes.append(f"{old} -> {new} ({json.dumps(value.strip())})")
        else:
            changes.append(f"{old} removed")
    return rewritten, changes


def target_bytes(target, path):
    """The bytes the files of ``target`` hold at ``path`` now; 0 for files not there.

    A directory target (``DIRECTORY_TARGETS``) holds ``target.files``; a file
    target is its own file, a database's journals beside it and the other
    files it lists: one named after its first file under the path's own name
    (the runtime state's last good copy), the rest beside it.
    """

    path = os.fspath(path)
    if target.key in DIRECTORY_TARGETS:
        names = [os.path.join(path, name) for name in target.files]
    else:
        directory = os.path.dirname(path)
        main = target.files[0]
        names = [
            path,
            *(path + suffix for suffix in DATABASE_SUFFIXES),
            *(path + name[len(main):] if name.startswith(main) else os.path.join(directory, name) for name in target.files[1:]),
        ]
    total = 0
    for name in names:
        try:
            info = os.lstat(name)
        except OSError:
            continue
        if stat.S_ISREG(info.st_mode):
            total += info.st_size
    return total


def mount_filesystem(path, mountinfo=MOUNTINFO):
    """The filesystem type ``path`` is written to: that of the mount holding its nearest existing ancestor.

    None where the mount table cannot be read.
    """

    return mount_of(path, mountinfo)[1]


def mount_of(path, mountinfo=MOUNTINFO):
    """``(mount point, filesystem type)`` of the mount holding the nearest existing ancestor of ``path``.

    The deepest mount point that holds it, the later of two mounted on one
    point; ``(None, None)`` where the mount table cannot be read.
    """

    existing = os.path.abspath(os.fspath(path))
    while not os.path.exists(existing) and os.path.dirname(existing) != existing:
        existing = os.path.dirname(existing)
    real = os.path.realpath(existing)
    try:
        with open(mountinfo, encoding="utf-8", errors="surrogateescape") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return None, None
    best, best_point, best_length = None, None, -1
    for line in lines:
        fields = line.split()
        if "-" not in fields[6:]:
            continue
        separator = fields.index("-", 6)
        if len(fields) <= separator + 1:
            continue
        mount_point = _unescaped(fields[4])
        inside = real == mount_point or real.startswith(mount_point.rstrip("/") + "/")
        if inside and len(mount_point) >= best_length:
            best, best_point, best_length = fields[separator + 1], mount_point, len(mount_point)
    return best_point, best


def volatile_targets(paths, mountinfo=MOUNTINFO):
    """Each target that must survive a reboot but is written to RAM: ``(target, path, filesystem)``.

    ``paths`` maps a target's key to the path it runs. A live target and a
    trace may live in RAM; the history and the state may not without losing
    what the target names as lost.
    """

    found = []
    for key, path in paths.items():
        target = TARGET[key]
        if target.kind in (LIVE, TRACE) or not path:
            continue
        filesystem = mount_filesystem(path, mountinfo)
        if filesystem in VOLATILE_FILESYSTEMS:
            found.append((target, os.fspath(path), filesystem))
    return found


@dataclass(frozen=True)
class Memory:
    """RAM and swap as the kernel reports them, in MB."""

    total_mb: int
    available_mb: int
    swap_total_mb: int
    swap_free_mb: int


def memory(meminfo=MEMINFO):
    """The system's RAM and swap (``/proc/meminfo``), or None where it cannot be read."""

    try:
        with open(meminfo, encoding="utf-8") as handle:
            values = {
                parts[0].rstrip(":"): int(parts[1])
                for parts in (line.split() for line in handle)
                if len(parts) >= 2 and parts[1].isdigit()
            }
    except OSError:
        return None
    if "MemTotal" not in values or "MemAvailable" not in values:
        return None
    return Memory(
        values["MemTotal"] // 1024,
        values["MemAvailable"] // 1024,
        values.get("SwapTotal", 0) // 1024,
        values.get("SwapFree", 0) // 1024,
    )


def filesystem_space(path):
    """``(size_mb, used_mb)`` of the filesystem ``path`` is written to, or None where it cannot be read."""

    existing = os.path.abspath(os.fspath(path))
    while not os.path.exists(existing) and os.path.dirname(existing) != existing:
        existing = os.path.dirname(existing)
    try:
        stats = os.statvfs(existing)
    except OSError:
        return None
    size = stats.f_blocks * stats.f_frsize
    free = stats.f_bfree * stats.f_frsize
    return size // (1024 * 1024), (size - free) // (1024 * 1024)


def ram_findings(paths, mountinfo=MOUNTINFO, meminfo=MEMINFO, space=filesystem_space):
    """What the memory says about these write targets, as ``(level, code, message, details)``.

    A RAM disk (tmpfs) takes its pages from the same memory the EMS, the
    dashboard and InfluxDB run in, and one mounted without a size may grow to
    half of it: on a board with 1 or 2 GB a large file there pushes the system
    into swap, slows it and can stop it. So a RAM disk that may take more than
    a quarter of the memory, one that is nearly full, and a memory that is
    nearly used up are named; the first line always says what there is.
    """

    found = []
    total = memory(meminfo)
    if total is not None:
        swap_used = total.swap_total_mb - total.swap_free_mb
        found.append((
            "ok",
            "memory",
            f"Memory: {total.available_mb} of {total.total_mb} MB available, "
            f"swap {swap_used} of {total.swap_total_mb} MB in use",
            {"total_mb": total.total_mb, "available_mb": total.available_mb,
             "swap_total_mb": total.swap_total_mb, "swap_used_mb": swap_used},
        ))
        if total.available_mb < max(LOW_MEMORY_MB, total.total_mb * LOW_MEMORY_SHARE):
            found.append((
                "warning",
                "memory_low",
                f"Only {total.available_mb} of {total.total_mb} MB memory available "
                f"(swap {swap_used} MB in use): the system may slow down or stop",
                {"total_mb": total.total_mb, "available_mb": total.available_mb, "swap_used_mb": swap_used},
            ))
    disks = {}
    for key, path in paths.items():
        if not path or TARGET[key].kind == TRACE:
            continue
        mount_point, filesystem = mount_of(path, mountinfo)
        if filesystem not in VOLATILE_FILESYSTEMS:
            continue
        usage = space(path)
        if usage is None:
            continue
        disks.setdefault((mount_point, filesystem, *usage), []).append((key, os.fspath(path)))
    for (mount_point, filesystem, size_mb, used_mb), held in disks.items():
        labels = " and ".join(TARGET[key].label for key, _path in held)
        details = {
            "target": held[0][0],
            "targets": [key for key, _path in held],
            "path": held[0][1],
            "mount_point": mount_point,
            "filesystem": filesystem,
            "size_mb": size_mb,
            "used_mb": used_mb,
        }
        if total is not None and size_mb > total.total_mb * RAM_DISK_SHARE_LIMIT:
            found.append((
                "warning",
                "storage_ram_unbounded",
                f"{labels}: the RAM disk at {mount_point} may grow to {size_mb} of the "
                f"{total.total_mb} MB memory; give it a size (for example size=16m) so a full disk "
                "refuses a write instead of the system running out of memory",
                details,
            ))
        if size_mb and used_mb >= size_mb * RAM_DISK_FULL_SHARE:
            found.append((
                "warning",
                "storage_ram_full",
                f"{labels}: the RAM disk at {mount_point} is {used_mb} of {size_mb} MB full",
                details,
            ))
    return found


def _unescaped(text):
    """A mount point as ``/proc/self/mountinfo`` writes it, its octal escapes (``\\040`` for a space) undone."""

    out, index = [], 0
    while index < len(text):
        if text[index] == "\\" and index + 4 <= len(text) and text[index + 1:index + 4].isdigit():
            out.append(chr(int(text[index + 1:index + 4], 8)))
            index += 4
        else:
            out.append(text[index])
            index += 1
    return "".join(out)

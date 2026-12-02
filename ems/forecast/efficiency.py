# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""How well each device turns energy into energy, measured from its own five-minute history.

A five-minute window is sorted by what the device did in it:

- ``direct``: PV straight to the house, the battery quiet;
- ``discharge``: the battery to the house, no PV, no grid input;
- ``pv_charge``: PV into the battery, nothing to the house;
- ``ac_charge``: the grid into the battery, no PV;
- ``idle``: nothing in and nothing out, the battery feeding the device itself.

The battery's power is the one its BMS measures (voltage times current,
``battery_pack.flow_w`` summed over a device's packs, positive while it
charges). The device's own ``pack_in`` and ``pack_out`` equal its output or
its grid input to the watt, so they show no loss; without the BMS's figures
only the direct path is told, from windows in which the device reports its
battery idle.

Each local day keeps sums (``DayStats``), so a period is the sum of its days.
A straight line through (output, input) gives a path's proportional
efficiency, one over its slope, and the loss it has while it runs, its
intercept; a path needs ``MIN_WINDOWS`` windows before it says anything.

Import-side-effect-free.
"""

from dataclasses import dataclass, field

WINDOW_SECONDS = 300
MIN_WINDOWS = 24
ACTIVE_W = 20.0
NONE_W = 1.0
FLOW_QUIET_W = 5.0
RATIO_BOUNDS = (0.3, 1.05)
REPORT_POWERS_W = (100, 300, 600)
LINE_PATHS = ("direct", "discharge")
RATIO_PATHS = ("pv_charge", "ac_charge")


@dataclass(frozen=True)
class Window:
    """One device's five-minute means; ``flow`` is the BMS's battery power, ``None`` where it has none."""

    start: int
    device: str
    solar: float
    output: float
    grid_input: float
    flow: float | None = None
    pack_in: float | None = None
    pack_out: float | None = None


@dataclass
class Line:
    """The sums a least-squares line through ``(x, y)`` needs."""

    n: int = 0
    sx: float = 0.0
    sy: float = 0.0
    sxx: float = 0.0
    sxy: float = 0.0

    def add(self, x, y):
        self.n += 1
        self.sx += x
        self.sy += y
        self.sxx += x * x
        self.sxy += x * y

    def merge(self, other):
        self.n += other.n
        self.sx += other.sx
        self.sy += other.sy
        self.sxx += other.sxx
        self.sxy += other.sxy

    def fit(self):
        """``(slope, intercept)``, or ``None`` with too few windows or no spread in ``x``."""

        if self.n < MIN_WINDOWS:
            return None
        spread = self.n * self.sxx - self.sx * self.sx
        if spread <= 1e-9 * max(1.0, self.sxx):
            return None
        slope = (self.n * self.sxy - self.sx * self.sy) / spread
        intercept = (self.sy - slope * self.sx) / self.n
        if slope <= 0:
            return None
        return slope, intercept


@dataclass
class Ratio:
    """Energy given to a path and what came out of it, in watt-means summed over windows."""

    n: int = 0
    given: float = 0.0
    got: float = 0.0

    def add(self, given, got):
        self.n += 1
        self.given += given
        self.got += got

    def merge(self, other):
        self.n += other.n
        self.given += other.given
        self.got += other.got

    def value(self):
        if self.n < MIN_WINDOWS or self.given <= 0:
            return None
        return self.got / self.given


@dataclass
class DayStats:
    """One device's sums for one local day."""

    device: str
    day: str
    direct: Line = field(default_factory=Line)
    discharge: Line = field(default_factory=Line)
    pv_charge: Ratio = field(default_factory=Ratio)
    ac_charge: Ratio = field(default_factory=Ratio)
    idle_n: int = 0
    idle_sum: float = 0.0

    def merge(self, other):
        for name in LINE_PATHS + RATIO_PATHS:
            getattr(self, name).merge(getattr(other, name))
        self.idle_n += other.idle_n
        self.idle_sum += other.idle_sum

    def fields(self):
        """The sums as flat numbers, the way the forecast bucket keeps them."""

        values = {}
        for name in LINE_PATHS:
            line = getattr(self, name)
            values.update({f"{name}_n": line.n, f"{name}_sx": line.sx, f"{name}_sy": line.sy, f"{name}_sxx": line.sxx, f"{name}_sxy": line.sxy})
        for name in RATIO_PATHS:
            ratio = getattr(self, name)
            values.update({f"{name}_n": ratio.n, f"{name}_given": ratio.given, f"{name}_got": ratio.got})
        values.update({"idle_n": self.idle_n, "idle_sum": self.idle_sum})
        return values

    @classmethod
    def from_fields(cls, device, day, values):
        def number(key):
            try:
                return float(values.get(key) or 0.0)
            except (TypeError, ValueError):
                return 0.0

        stats = cls(device=device, day=day)
        for name in LINE_PATHS:
            setattr(
                stats,
                name,
                Line(int(number(f"{name}_n")), number(f"{name}_sx"), number(f"{name}_sy"), number(f"{name}_sxx"), number(f"{name}_sxy")),
            )
        for name in RATIO_PATHS:
            setattr(stats, name, Ratio(int(number(f"{name}_n")), number(f"{name}_given"), number(f"{name}_got")))
        stats.idle_n = int(number("idle_n"))
        stats.idle_sum = number("idle_sum")
        return stats


def _within(got, given):
    return given > 0 and RATIO_BOUNDS[0] <= got / given <= RATIO_BOUNDS[1]


def classify(window):
    """``(path, x, y)`` the window adds to, or ``None``; for a ratio path ``x`` is given and ``y`` got."""

    solar, output, grid = window.solar, window.output, window.grid_input
    flow = window.flow
    if flow is None:
        battery_quiet = (window.pack_in or 0.0) < NONE_W and (window.pack_out or 0.0) < NONE_W
        if battery_quiet and grid < NONE_W and solar > ACTIVE_W and output > ACTIVE_W and _within(output, solar):
            return "direct", output, solar
        return None
    if abs(flow) < FLOW_QUIET_W and grid < NONE_W and solar > ACTIVE_W and output > ACTIVE_W and _within(output, solar):
        return "direct", output, solar
    if solar < NONE_W and grid < NONE_W and flow < -ACTIVE_W and output > NONE_W and _within(output, -flow):
        return "discharge", output, -flow
    if output < NONE_W and grid < NONE_W and solar > ACTIVE_W and flow > ACTIVE_W and _within(flow, solar):
        return "pv_charge", solar, flow
    if solar < NONE_W and output < NONE_W and grid > ACTIVE_W and flow > ACTIVE_W and _within(flow, grid):
        return "ac_charge", grid, flow
    if solar < NONE_W and output < NONE_W and grid < NONE_W:
        return "idle", 0.0, max(0.0, -flow)
    return None


def day_stats(windows, day_of):
    """``{(device, day): DayStats}`` from five-minute windows; ``day_of(epoch)`` names a window's local day."""

    result = {}
    for window in windows:
        sorted_as = classify(window)
        if sorted_as is None:
            continue
        path, x, y = sorted_as
        key = (window.device, day_of(window.start))
        stats = result.get(key)
        if stats is None:
            stats = result[key] = DayStats(device=window.device, day=key[1])
        if path in LINE_PATHS:
            getattr(stats, path).add(x, y)
        elif path in RATIO_PATHS:
            getattr(stats, path).add(x, y)
        else:
            stats.idle_n += 1
            stats.idle_sum += y
    return result


def efficiency_at(fit, power):
    """The efficiency of a fitted path at ``power`` watts out."""

    slope, intercept = fit
    needed = slope * power + intercept
    return power / needed if needed > 0 else None


def _line_figures(line):
    fit = line.fit()
    if fit is None:
        return None
    slope, intercept = fit
    mean_out = line.sx / line.n
    return {
        "efficiency": round(1.0 / slope, 4),
        "running_loss_w": round(intercept, 1),
        "at_w": {str(power): _rounded(efficiency_at(fit, power)) for power in REPORT_POWERS_W},
        "typical_w": round(mean_out, 0),
        "typical": _rounded(efficiency_at(fit, mean_out)),
        "windows": line.n,
    }


def _rounded(value, digits=4):
    return None if value is None else round(value, digits)


def summarize(stats):
    """The figures of one device, or of several summed: each path's, the battery's round trip and its idle draw."""

    total = DayStats(device="", day="")
    for item in stats:
        total.merge(item)
    direct = _line_figures(total.direct)
    discharge = _line_figures(total.discharge)
    pv_charge = total.pv_charge.value()
    ac_charge = total.ac_charge.value()
    battery_path = pv_charge * discharge["typical"] if pv_charge is not None and discharge and discharge["typical"] else None
    ac_round_trip = ac_charge * discharge["typical"] if ac_charge is not None and discharge and discharge["typical"] else None
    return {
        "direct": direct,
        "discharge": discharge,
        "pv_charge": {"efficiency": _rounded(pv_charge), "windows": total.pv_charge.n} if pv_charge is not None else None,
        "ac_charge": {"efficiency": _rounded(ac_charge), "windows": total.ac_charge.n} if ac_charge is not None else None,
        "battery_path": _rounded(battery_path),
        "ac_round_trip": _rounded(ac_round_trip),
        "idle_w": round(total.idle_sum / total.idle_n, 1) if total.idle_n >= MIN_WINDOWS else None,
        "days": len({item.day for item in stats}),
    }


def measured_battery(summary):
    """What the calculator takes from a summary: ``{pack, device}`` efficiency, running loss and standby, or ``None`` each."""

    discharge = (summary or {}).get("discharge")
    if not discharge:
        return {"pack": None, "device": None}
    discharge_efficiency = discharge["efficiency"]
    running = max(0.0, discharge["running_loss_w"])
    idle = summary.get("idle_w")
    result = {"pack": None, "device": None}
    pv_charge = (summary.get("pv_charge") or {}).get("efficiency")
    if pv_charge:
        result["pack"] = {"efficiency": round(pv_charge * discharge_efficiency, 3), "running_loss_w": round(running, 1), "standby_w": 0.0}
    ac_charge = (summary.get("ac_charge") or {}).get("efficiency")
    if ac_charge:
        result["device"] = {
            "efficiency": round(ac_charge * discharge_efficiency, 3),
            "running_loss_w": round(running, 1),
            "standby_w": round(idle, 1) if idle is not None else None,
        }
    return result

# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Central Zendure hardware / write-profile registry.

The single source of truth shared by discovery, proposal generation, config
validation, runtime device construction, write-adapter selection and
diagnostics. Hardware identity is resolved from an explicit product/model name,
never from a topic family and never from a substring guess.

A device may only accept a power write when its resolved hardware profile carries
an *implemented* ``power_write_profile`` and the requested operation is supported;
every other device — unknown, deferred (ACE 1500), or conditionally excluded
(SuperBase) — stays telemetry-only.
"""

import re
from dataclasses import dataclass

from ems.power_direction import (
    OPERATION_CHARGE,
    OPERATION_DISCHARGE,
    OPERATION_IDLE,
    operation_for_target,
)
from ems.winter_policies import BATTERY_ONLY, PV_BATTERY

# Verified write-protocol families. ``telemetry_only`` is intentionally NOT an
# implemented write profile: a device that resolves to it can never publish.
WRITE_PROFILE_ZENSDK_PROPERTIES = "zensdk_properties_write"
WRITE_PROFILE_LEGACY_HUB = "legacy_hub_device_automation"
WRITE_PROFILE_LEGACY_OBJECT = "legacy_object_device_automation"
WRITE_PROFILE_TELEMETRY_ONLY = "telemetry_only"

IMPLEMENTED_WRITE_PROFILES = frozenset(
    {
        WRITE_PROFILE_ZENSDK_PROPERTIES,
        WRITE_PROFILE_LEGACY_HUB,
        WRITE_PROFILE_LEGACY_OBJECT,
    }
)

# The neutral per-device operations and the sign mapping live in
# ``ems.power_direction``; they are re-exported here so the transport modules
# that grew up around this registry keep their import site.

# Validation maturity of a profile, surfaced to operators (never a write gate).
VALIDATION_EXISTING_SUPPORT = "existing_support"
VALIDATION_COMMUNITY_REQUIRED = "community_hardware_validation_required"
VALIDATION_DEFERRED = "deferred"
VALIDATION_TELEMETRY_ONLY = "telemetry_only"

# What a model's AC charge permission rests on. ``supports_charge`` says whether
# the EMS will ever command a charge; this says why, so a catalogue claim is
# never mistaken for an observation. The owner's device catalogue notes that an
# AC connector does not by itself mean the battery can be charged from AC, which
# is exactly the distinction this keeps.
CHARGE_EVIDENCE_MEASURED = "measured"
CHARGE_EVIDENCE_VENDOR_CATALOGUE = "vendor_catalogue"
CHARGE_EVIDENCE_NONE = "none"


@dataclass(frozen=True)
class ZendureHardwareProfile:
    canonical_name: str
    display_label: str
    hardware_generation: str
    aliases: tuple[str, ...]
    power_write_profile: str
    supports_discharge: bool
    supports_idle: bool
    supports_charge: bool
    validation_status: str
    charge_evidence: str = CHARGE_EVIDENCE_NONE
    # The AC charge power Zendure itself states for the model (datasheet,
    # manual or support article). It caps the ceiling a device reports and
    # stands in for one it does not report; 0 where Zendure names none.
    rated_charge_power_w: int = 0
    # Source-backed MQTT-writable properties; empty = no verified contract.
    state_property_writes: tuple[str, ...] = ()
    device_settings: tuple[str, ...] = ()
    # What the model can have: PV inputs, a battery, or both (the classes of
    # ems.winter_policies), from the vendor's own product facts; None where no
    # source says. A battery the model can hold is present only once the
    # device reports packs.
    energy_class: str | None = None

    @property
    def writable(self) -> bool:
        return self.power_write_profile in IMPLEMENTED_WRITE_PROFILES

    def supports_property_write(self, name) -> bool:
        return name in self.state_property_writes

    @property
    def supported_operations(self) -> tuple[str, ...]:
        ops = []
        if self.supports_discharge:
            ops.append(OPERATION_DISCHARGE)
        if self.supports_idle:
            ops.append(OPERATION_IDLE)
        if self.supports_charge:
            ops.append(OPERATION_CHARGE)
        return tuple(ops)

    def supports_operation(self, operation: str) -> bool:
        return operation in self.supported_operations


_ZENSDK_STATE_PROPERTIES = ("smartMode", "acMode", "outputLimit", "inputLimit")
_ZENSDK_DEVICE_SETTINGS = ("light", "fan", "buzzer", "auto_heat")

_HARDWARE_PROFILES: tuple[ZendureHardwareProfile, ...] = (
    ZendureHardwareProfile(
        canonical_name="solarflow_800",
        display_label="SolarFlow 800",
        energy_class=PV_BATTERY,
        hardware_generation="solarflow_zensdk",
        aliases=("SolarFlow 800", "SolarFlow800"),
        power_write_profile=WRITE_PROFILE_ZENSDK_PROPERTIES,
        supports_discharge=True,
        supports_idle=True,
        # Vendor manual (V20250220): an on-grid input mode sets the AC charging
        # power; AC input/output rated 800 W.
        supports_charge=True,
        charge_evidence=CHARGE_EVIDENCE_VENDOR_CATALOGUE,
        rated_charge_power_w=800,
        validation_status=VALIDATION_EXISTING_SUPPORT,
        state_property_writes=_ZENSDK_STATE_PROPERTIES,
        device_settings=_ZENSDK_DEVICE_SETTINGS,
    ),
    ZendureHardwareProfile(
        canonical_name="solarflow_800_pro",
        display_label="SolarFlow 800 Pro",
        energy_class=PV_BATTERY,
        hardware_generation="solarflow_zensdk",
        aliases=("SolarFlow 800 Pro", "SolarFlow800Pro"),
        power_write_profile=WRITE_PROFILE_ZENSDK_PROPERTIES,
        supports_discharge=True,
        supports_idle=True,
        # Vendor manual: max. AC continuous input power 1000 W.
        supports_charge=True,
        charge_evidence=CHARGE_EVIDENCE_VENDOR_CATALOGUE,
        rated_charge_power_w=1000,
        validation_status=VALIDATION_EXISTING_SUPPORT,
        state_property_writes=_ZENSDK_STATE_PROPERTIES,
        device_settings=_ZENSDK_DEVICE_SETTINGS,
    ),
    ZendureHardwareProfile(
        canonical_name="solarflow_800_pro_2",
        display_label="SolarFlow 800 Pro 2",
        energy_class=PV_BATTERY,
        hardware_generation="solarflow_zensdk",
        aliases=("SolarFlow 800 Pro 2", "SolarFlow800Pro2"),
        power_write_profile=WRITE_PROFILE_ZENSDK_PROPERTIES,
        supports_discharge=True,
        supports_idle=True,
        # Measured on real hardware 2026-09-13: the atomic charge set drew the
        # commanded power at acStatus 2.
        supports_charge=True,
        validation_status=VALIDATION_EXISTING_SUPPORT,
        charge_evidence=CHARGE_EVIDENCE_MEASURED,
        rated_charge_power_w=1000,
        state_property_writes=_ZENSDK_STATE_PROPERTIES,
        device_settings=_ZENSDK_DEVICE_SETTINGS,
    ),
    ZendureHardwareProfile(
        canonical_name="solarflow_800_plus",
        display_label="SolarFlow 800 Plus",
        energy_class=PV_BATTERY,
        hardware_generation="solarflow_zensdk",
        aliases=("SolarFlow 800 Plus", "SolarFlow800Plus"),
        power_write_profile=WRITE_PROFILE_ZENSDK_PROPERTIES,
        supports_discharge=True,
        supports_idle=True,
        # Vendor spec sheet: 1000 W AC input; Zendure-HA gives it the same
        # 1000 W charge limit as the 800 Pro.
        supports_charge=True,
        charge_evidence=CHARGE_EVIDENCE_VENDOR_CATALOGUE,
        rated_charge_power_w=1000,
        validation_status=VALIDATION_EXISTING_SUPPORT,
        state_property_writes=_ZENSDK_STATE_PROPERTIES,
        device_settings=_ZENSDK_DEVICE_SETTINGS,
    ),
    ZendureHardwareProfile(
        canonical_name="solarflow_1600_ac_plus",
        display_label="SolarFlow 1600 AC+",
        # Vendor: 1600 W AC, no MPPT; panels only through their own micro-inverters.
        energy_class=BATTERY_ONLY,
        hardware_generation="solarflow_zensdk",
        aliases=("SolarFlow 1600 AC+", "SolarFlow1600AC+"),
        power_write_profile=WRITE_PROFILE_ZENSDK_PROPERTIES,
        supports_discharge=True,
        supports_idle=True,
        # Vendor support: 1400 W for a single unit, up to 1600 W with
        # additional battery modules.
        supports_charge=True,
        charge_evidence=CHARGE_EVIDENCE_VENDOR_CATALOGUE,
        rated_charge_power_w=1600,
        validation_status=VALIDATION_EXISTING_SUPPORT,
        state_property_writes=_ZENSDK_STATE_PROPERTIES,
        device_settings=_ZENSDK_DEVICE_SETTINGS,
    ),
    ZendureHardwareProfile(
        canonical_name="solarflow_2400_ac",
        display_label="SolarFlow 2400 AC",
        # Vendor FAQ: cannot connect to PV panels, AC-coupled storage only.
        energy_class=BATTERY_ONLY,
        hardware_generation="solarflow_zensdk",
        aliases=("SolarFlow 2400 AC", "SolarFlow2400AC"),
        power_write_profile=WRITE_PROFILE_ZENSDK_PROPERTIES,
        supports_discharge=True,
        supports_idle=True,
        # Vendor datasheet: 2400 W bidirectional AC charging/discharging.
        supports_charge=True,
        charge_evidence=CHARGE_EVIDENCE_VENDOR_CATALOGUE,
        rated_charge_power_w=2400,
        validation_status=VALIDATION_EXISTING_SUPPORT,
        state_property_writes=_ZENSDK_STATE_PROPERTIES,
        device_settings=_ZENSDK_DEVICE_SETTINGS,
    ),
    ZendureHardwareProfile(
        canonical_name="solarflow_2400_ac_plus",
        display_label="SolarFlow 2400 AC+",
        # Vendor FAQ: cannot be connected directly to PV modules.
        energy_class=BATTERY_ONLY,
        hardware_generation="solarflow_zensdk",
        aliases=("SolarFlow 2400 AC+", "SolarFlow2400AC+"),
        power_write_profile=WRITE_PROFILE_ZENSDK_PROPERTIES,
        supports_discharge=True,
        supports_idle=True,
        # Vendor datasheet: battery charge/discharge 2400 W max; the 3200 W AC
        # input of the on-grid terminal is more than the battery takes.
        supports_charge=True,
        charge_evidence=CHARGE_EVIDENCE_VENDOR_CATALOGUE,
        rated_charge_power_w=2400,
        validation_status=VALIDATION_EXISTING_SUPPORT,
        state_property_writes=_ZENSDK_STATE_PROPERTIES,
        device_settings=_ZENSDK_DEVICE_SETTINGS,
    ),
    ZendureHardwareProfile(
        canonical_name="solarflow_2400_pro",
        display_label="SolarFlow 2400 Pro",
        energy_class=PV_BATTERY,
        hardware_generation="solarflow_zensdk",
        aliases=("SolarFlow 2400 Pro", "SolarFlow2400Pro"),
        power_write_profile=WRITE_PROFILE_ZENSDK_PROPERTIES,
        supports_discharge=True,
        supports_idle=True,
        # Vendor manual and spec sheet: battery charge/discharge 2400 W max; the
        # 3200 W AC input of the on-grid terminal is more than the battery takes.
        supports_charge=True,
        charge_evidence=CHARGE_EVIDENCE_VENDOR_CATALOGUE,
        rated_charge_power_w=2400,
        validation_status=VALIDATION_EXISTING_SUPPORT,
        state_property_writes=_ZENSDK_STATE_PROPERTIES,
        device_settings=_ZENSDK_DEVICE_SETTINGS,
    ),
    ZendureHardwareProfile(
        # Only the Mix variant of the 4000 exists; the plain "SolarFlow 4000 AC+"
        # this profile was created under was a documentation error. The canonical
        # name is kept so configs already carrying it keep resolving, and both
        # word orders are accepted because the product is written either way.
        canonical_name="solarflow_4000_ac_plus",
        display_label="SolarFlow 4000 Mix AC+",
        # No class: the manual lists no DC PV input, the product FAQ a PV isolator.
        hardware_generation="solarflow_zensdk",
        aliases=(
            "SolarFlow 4000 Mix AC+",
            "SolarFlow Mix 4000 AC+",
            "SolarFlow 4000 AC+",
            "SolarFlow4000MixAC+",
            "SolarFlowMix4000AC+",
            "SolarFlow4000AC+",
        ),
        power_write_profile=WRITE_PROFILE_ZENSDK_PROPERTIES,
        supports_discharge=True,
        supports_idle=True,
        # Vendor: 4000 W AC input when hard-wired; on a Schuko plug the device
        # itself holds 3000 W.
        supports_charge=True,
        charge_evidence=CHARGE_EVIDENCE_VENDOR_CATALOGUE,
        rated_charge_power_w=4000,
        validation_status=VALIDATION_EXISTING_SUPPORT,
        state_property_writes=_ZENSDK_STATE_PROPERTIES,
        device_settings=_ZENSDK_DEVICE_SETTINGS,
    ),
    ZendureHardwareProfile(
        # No profile existed for this model at all, so it resolved to unknown and
        # stayed telemetry-only whatever the charge flag said.
        canonical_name="solarflow_3000_ac_plus",
        display_label="SolarFlow 3000 Mix AC+",
        # Vendor FAQ: no MPPT PV input.
        energy_class=BATTERY_ONLY,
        hardware_generation="solarflow_zensdk",
        aliases=(
            "SolarFlow 3000 Mix AC+",
            "SolarFlow Mix 3000 AC+",
            "SolarFlow3000MixAC+",
            "SolarFlowMix3000AC+",
        ),
        power_write_profile=WRITE_PROFILE_ZENSDK_PROPERTIES,
        supports_discharge=True,
        supports_idle=True,
        # Vendor datasheet: max. AC input 3000 W (800 W by default, 3000 W in
        # Premium mode).
        supports_charge=True,
        charge_evidence=CHARGE_EVIDENCE_VENDOR_CATALOGUE,
        rated_charge_power_w=3000,
        validation_status=VALIDATION_EXISTING_SUPPORT,
        state_property_writes=_ZENSDK_STATE_PROPERTIES,
        device_settings=_ZENSDK_DEVICE_SETTINGS,
    ),
    ZendureHardwareProfile(
        canonical_name="hyper_2000",
        display_label="Hyper 2000",
        energy_class=PV_BATTERY,
        hardware_generation="hub_hyper_legacy",
        aliases=("Hyper 2000", "Hyper 2000 3.0", "Hyper2000"),
        power_write_profile=WRITE_PROFILE_LEGACY_OBJECT,
        supports_discharge=True,
        supports_idle=True,
        # Vendor manual: AC rated power 1200 W; the battery side takes up to
        # 1600 W with two packs, more than the AC side delivers.
        supports_charge=True,
        charge_evidence=CHARGE_EVIDENCE_VENDOR_CATALOGUE,
        rated_charge_power_w=1200,
        validation_status=VALIDATION_COMMUNITY_REQUIRED,
    ),
    ZendureHardwareProfile(
        canonical_name="aio_2400",
        display_label="AIO 2400",
        energy_class=PV_BATTERY,
        hardware_generation="hub_hyper_legacy",
        aliases=("AIO 2400", "SolarFlow AIO ZY", "AIO2400"),
        power_write_profile=WRITE_PROFILE_LEGACY_OBJECT,
        supports_discharge=True,
        supports_idle=True,
        # AIO 2400 must reject negative (charge) targets.
        # Catalogue: different system architecture.
        supports_charge=False,
        charge_evidence=CHARGE_EVIDENCE_NONE,
        validation_status=VALIDATION_COMMUNITY_REQUIRED,
    ),
    ZendureHardwareProfile(
        canonical_name="hub_1200",
        display_label="Hub 1200",
        energy_class=PV_BATTERY,
        hardware_generation="hub_hyper_legacy",
        aliases=("Hub 1200", "SolarFlow Hub 1200", "SolarFlow 2.0", "Hub1200"),
        power_write_profile=WRITE_PROFILE_LEGACY_HUB,
        supports_discharge=True,
        supports_idle=True,
        # Catalogue: not directly; AC charging needs an ACE 1500.
        supports_charge=False,
        charge_evidence=CHARGE_EVIDENCE_NONE,
        validation_status=VALIDATION_COMMUNITY_REQUIRED,
    ),
    ZendureHardwareProfile(
        canonical_name="hub_2000",
        display_label="Hub 2000",
        energy_class=PV_BATTERY,
        hardware_generation="hub_hyper_legacy",
        aliases=("Hub 2000", "SolarFlow Hub 2000", "Hub2000"),
        power_write_profile=WRITE_PROFILE_LEGACY_HUB,
        supports_discharge=True,
        supports_idle=True,
        # Catalogue: not directly; AC charging needs an ACE 1500.
        supports_charge=False,
        charge_evidence=CHARGE_EVIDENCE_NONE,
        validation_status=VALIDATION_COMMUNITY_REQUIRED,
    ),
    ZendureHardwareProfile(
        canonical_name="ace_1500",
        display_label="ACE 1500",
        energy_class=PV_BATTERY,
        hardware_generation="hub_hyper_legacy",
        aliases=("ACE 1500", "ACE1500"),
        power_write_profile=WRITE_PROFILE_TELEMETRY_ONLY,
        supports_discharge=False,
        supports_idle=False,
        supports_charge=False,
        charge_evidence=CHARGE_EVIDENCE_NONE,
        # Paired and standalone modes need different semantics + flash-write
        # protection; deferred to a later release.
        validation_status=VALIDATION_DEFERRED,
    ),
    ZendureHardwareProfile(
        canonical_name="superbase_v4600",
        display_label="SuperBase V4600",
        energy_class=PV_BATTERY,
        hardware_generation="hub_hyper_legacy",
        aliases=("SuperBase V4600",),
        power_write_profile=WRITE_PROFILE_TELEMETRY_ONLY,
        supports_discharge=False,
        supports_idle=False,
        supports_charge=False,
        # The shared object contract is not verified against fixtures here.
        validation_status=VALIDATION_DEFERRED,
    ),
    ZendureHardwareProfile(
        canonical_name="superbase_v6400",
        display_label="SuperBase V6400",
        energy_class=PV_BATTERY,
        hardware_generation="hub_hyper_legacy",
        aliases=("SuperBase V6400",),
        power_write_profile=WRITE_PROFILE_TELEMETRY_ONLY,
        supports_discharge=False,
        supports_idle=False,
        supports_charge=False,
        validation_status=VALIDATION_DEFERRED,
    ),
)

HARDWARE_PROFILES: dict[str, ZendureHardwareProfile] = {
    prof.canonical_name: prof for prof in _HARDWARE_PROFILES
}


# Resolution confidence. Only ``exact``/``canonical`` identify a specific model
# and may therefore drive a hardware write; ``ambiguous``/``unknown`` stay
# telemetry-only. ``ambiguous`` means a Zendure family/brand word was recognized
# but the exact model was not, ``unknown`` means nothing matched. ``conflict``
# means two exact signals disagreed on the model — it is never writable.
CONFIDENCE_EXACT = "exact"
CONFIDENCE_CANONICAL = "canonical"
CONFIDENCE_AMBIGUOUS = "ambiguous"
CONFIDENCE_UNKNOWN = "unknown"
CONFIDENCE_CONFLICT = "conflict"

WRITABLE_CONFIDENCES = frozenset({CONFIDENCE_EXACT, CONFIDENCE_CANONICAL})

# Family/brand words that name a product line but not a specific model. A value
# made up entirely of these tokens is ambiguous, never a writable model: a bare
# "Hyper", "AIO" or "SolarFlow" must never inherit a write profile.
_FAMILY_BRAND_TOKENS = frozenset(
    {"hub", "hyper", "aio", "ace", "superbase", "solar", "flow", "solarflow"}
)


def _normalize(value) -> str:
    """Normalize a product string to lowercase space-separated model tokens.

    Real Zendure product strings are camelCase and glue letters to digits
    (``solarFlow800Pro``). Splitting camelCase and letter/digit boundaries before
    collapsing punctuation lets a glued string match the same alias as its
    spaced form, without dropping the numeric model identifier. A ``+`` is the
    ``plus`` model token (``AC+`` is the AC Plus, not the AC), so it becomes a
    word rather than punctuation.
    """

    text = str(value or "").replace("+", " plus ")
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)  # camelCase boundary
    text = re.sub(r"(?<=[A-Za-z])(?=[0-9])", " ", text)  # letter -> digit
    text = re.sub(r"(?<=[0-9])(?=[A-Za-z])", " ", text)  # digit -> letter
    text = re.sub(r"[^A-Za-z0-9]+", " ", text.lower())
    return text.strip()


@dataclass(frozen=True)
class HardwareProfileResolution:
    """Structured result of resolving a product string to a hardware profile."""

    profile_id: str | None
    confidence: str
    evidence: str
    matched_alias: str | None
    source_value: str | None

    @property
    def writable(self) -> bool:
        """True only when this resolution can authorize a real hardware write.

        Confidence alone is not authority: a telemetry-only model (ACE 1500,
        SuperBase) resolves with exact confidence but carries no implemented
        write profile. Writability requires an exact/canonical match to a
        resolved profile that is implemented-writable with at least one
        supported operation.
        """

        if self.profile_id is None or self.confidence not in WRITABLE_CONFIDENCES:
            return False
        profile = HARDWARE_PROFILES.get(self.profile_id)
        return (
            profile is not None
            and profile.writable
            and bool(profile.supported_operations)
        )


# Exact canonical id (e.g. "hyper_2000" pinned in config), matched case-folded
# on the raw string so it stays distinct from the human alias "Hyper 2000".
_CANONICAL_RAW: dict[str, ZendureHardwareProfile] = {
    _prof.canonical_name.strip().lower(): _prof for _prof in _HARDWARE_PROFILES
}
_CANONICAL_INDEX: dict[str, ZendureHardwareProfile] = {
    _normalize(_prof.canonical_name): _prof for _prof in _HARDWARE_PROFILES
}
# Normalized alias -> (profile, original alias); the first-declared (primary)
# alias wins when two spellings normalize to the same key.
_ALIAS_INDEX: dict[str, tuple[ZendureHardwareProfile, str]] = {}
for _prof in _HARDWARE_PROFILES:
    for _alias in _prof.aliases:
        _ALIAS_INDEX.setdefault(_normalize(_alias), (_prof, _alias))


def _is_ambiguous_family(name: str) -> bool:
    tokens = [t for t in name.split(" ") if t]
    return bool(tokens) and all(t in _FAMILY_BRAND_TOKENS for t in tokens)


def resolve_hardware_profile_detail(product) -> HardwareProfileResolution:
    """Resolve a product/model string to structured resolution metadata.

    Identity is proven only by an exact (normalized) alias or canonical name.
    Substrings never match (``SuperHub`` is not ``hub``), a bare family/brand
    word is ``ambiguous``, and everything else is ``unknown``; none of the latter
    two produces a writable profile.
    """

    source = None if product is None else str(product)
    raw = str(product or "").strip().lower()
    canonical_raw = _CANONICAL_RAW.get(raw)
    if canonical_raw is not None:
        return HardwareProfileResolution(
            canonical_raw.canonical_name,
            CONFIDENCE_CANONICAL,
            f"canonical:{canonical_raw.canonical_name}",
            None,
            source,
        )
    name = _normalize(product)
    if not name:
        return HardwareProfileResolution(None, CONFIDENCE_UNKNOWN, "empty", None, source)
    alias_hit = _ALIAS_INDEX.get(name)
    if alias_hit is not None:
        profile, alias = alias_hit
        return HardwareProfileResolution(
            profile.canonical_name, CONFIDENCE_EXACT, f"alias:{alias}", alias, source
        )
    canonical = _CANONICAL_INDEX.get(name)
    if canonical is not None:
        return HardwareProfileResolution(
            canonical.canonical_name,
            CONFIDENCE_CANONICAL,
            f"canonical:{canonical.canonical_name}",
            None,
            source,
        )
    if _is_ambiguous_family(name):
        return HardwareProfileResolution(
            None, CONFIDENCE_AMBIGUOUS, f"ambiguous_family:{name}", None, source
        )
    return HardwareProfileResolution(None, CONFIDENCE_UNKNOWN, "no_match", None, source)


# Evidence sources for a device's hardware model, in precedence order. A reviewed
# user selection and an already-persisted profile are *decisive* (the operator
# has committed to them); the remaining discovery sources are corroborating —
# agreeing exacts stay exact, disagreeing exacts become a conflict.
EVIDENCE_USER_SELECTION = "user_selection"
EVIDENCE_EXISTING_CONFIG = "existing_config"
EVIDENCE_CLOUD_DEVICE_LIST = "cloud_device_list"
EVIDENCE_FULL_REPORT = "full_report"
EVIDENCE_RETAINED_METADATA = "retained_metadata"
EVIDENCE_PRODUCT_KEY = "product_key"

# Sources whose exact evidence overrides lower tiers instead of conflicting with
# them: the operator has reviewed/committed, so their choice is authoritative.
_DECISIVE_EVIDENCE_SOURCES = (EVIDENCE_USER_SELECTION, EVIDENCE_EXISTING_CONFIG)


@dataclass(frozen=True)
class HardwareProfileEvidence:
    """One observation of a device's hardware model from a named source."""

    source: str
    value: str
    resolved_profile: str | None
    confidence: str
    observed_at: float | None = None


def make_hardware_profile_evidence(
    source, value, *, observed_at=None
) -> HardwareProfileEvidence:
    """Build an evidence record by resolving ``value`` through the registry."""

    detail = resolve_hardware_profile_detail(value)
    return HardwareProfileEvidence(
        source=str(source),
        value="" if value is None else str(value),
        resolved_profile=detail.profile_id,
        confidence=detail.confidence,
        observed_at=observed_at,
    )


def resolve_hardware_profile_evidence(evidences) -> HardwareProfileResolution:
    """Resolve many model observations into one resolution, detecting conflicts.

    Only exact/canonical evidence identifies a model. A decisive source (a
    reviewed user selection or an already-persisted profile) wins outright.
    Otherwise the corroborating discovery evidence must agree: two exact signals
    for *different* models produce a ``conflict`` that is never writable, so a
    misidentified device can never authorize a write. Weaker (ambiguous/unknown)
    evidence never overrides and never causes a conflict.
    """

    identified = [
        ev
        for ev in evidences
        if ev.resolved_profile is not None and ev.confidence in WRITABLE_CONFIDENCES
    ]
    if not identified:
        return HardwareProfileResolution(None, CONFIDENCE_UNKNOWN, "no_evidence", None, None)

    for source in _DECISIVE_EVIDENCE_SOURCES:
        decisive = [ev for ev in identified if ev.source == source]
        if decisive:
            ev = decisive[0]
            return HardwareProfileResolution(
                ev.resolved_profile,
                ev.confidence,
                f"{ev.source}:{ev.resolved_profile}",
                None,
                ev.value,
            )

    distinct = {ev.resolved_profile for ev in identified}
    if len(distinct) > 1:
        return HardwareProfileResolution(
            None,
            CONFIDENCE_CONFLICT,
            "conflict:" + ",".join(sorted(distinct)),
            None,
            None,
        )
    ev = identified[0]
    return HardwareProfileResolution(
        ev.resolved_profile,
        ev.confidence,
        f"{ev.source}:{ev.resolved_profile}",
        None,
        ev.value,
    )


def resolve_hardware_profile(product) -> ZendureHardwareProfile | None:
    """Resolve a product/model name to a hardware profile, or ``None``.

    Only an exactly identified model (``exact``/``canonical`` confidence) returns
    a profile; a bare family word or an unknown name returns ``None`` so the
    device stays telemetry-only. See :func:`resolve_hardware_profile_detail` for
    the confidence and evidence behind the decision.
    """

    detail = resolve_hardware_profile_detail(product)
    if detail.profile_id is None:
        return None
    return HARDWARE_PROFILES[detail.profile_id]


def resolve_device_profile(pinned, observed_product):
    """A device's model id from its config pin and the product its report names, or ``None``.

    The pin is decisive and the report corroborates it, the precedence
    discovery uses.
    """

    return resolve_hardware_profile_evidence(
        [
            make_hardware_profile_evidence(EVIDENCE_EXISTING_CONFIG, pinned),
            make_hardware_profile_evidence(EVIDENCE_FULL_REPORT, observed_product),
        ]
    ).profile_id


def profile_energy_class(profile_id):
    """The energy class the catalogue names for a model id, or ``None``."""

    profile = hardware_profile_by_name(profile_id) if profile_id else None
    return profile.energy_class if profile else None


def device_model_class(dev):
    """The catalogue's energy class for a controller device's model, or ``None``.

    A local HTTP device resolves its model from its pin and its report; an MQTT
    device carries the pin it was configured with.
    """

    resolve = getattr(dev, "resolved_hardware_profile", None)
    profile_id = resolve() if callable(resolve) else getattr(dev, "hardware_profile", None)
    return profile_energy_class(profile_id)


def hardware_profile_by_name(canonical_name) -> ZendureHardwareProfile | None:
    """Look up a profile by its canonical name (used when config pins one).

    Matches the exact canonical id first (so glued letter/digit ids such as
    ``superbase_v4600`` survive normalization), then a normalized form.
    """

    raw = str(canonical_name or "").strip().lower()
    if raw in _CANONICAL_RAW:
        return _CANONICAL_RAW[raw]
    return HARDWARE_PROFILES.get(_normalize(canonical_name).replace(" ", "_"))


def hardware_profile_matches_generation(profile, hardware_generation) -> bool:
    """Whether a concrete model can be reviewed under a telemetry generation.

    The local generations describe both the observed telemetry layout and the
    hardware line. Zendure Cloud MQTT is transport/display grouping only, so an
    exact model from either hardware line may be selected there. Keeping this
    compatibility rule in Core prevents the browser from inventing authority.
    """

    if not isinstance(profile, ZendureHardwareProfile):
        return False
    generation = str(hardware_generation or "").strip()
    return not generation or generation in {
        profile.hardware_generation,
        "zendure_cloud",
    }


def hardware_profile_selector_options() -> list[dict]:
    """Registry-derived options for the concrete Admin hardware-model selector.

    An explicit telemetry-only unknown option comes first, followed by every
    concrete model in registry order. Compatibility aliases are retained for old
    Admin clients, while the normalized browser/API contract uses ``id``,
    ``generation``, ``control_supported`` and ``validation_maturity``, and
    ``energy_class`` says what the model is (``pv_battery``, ``battery_only``).
    """

    options = [
        {
            "id": "",
            "value": "",
            "label": "Unknown / telemetry only",
            "generation": None,
            "control_supported": False,
            "auto": False,
            "telemetry_only": True,
            "supported_operations": [],
            "power_write_profile": None,
            "validation_maturity": VALIDATION_TELEMETRY_ONLY,
            "validation_status": None,
            "energy_class": None,
        }
    ]
    for prof in _HARDWARE_PROFILES:
        telemetry_only = not prof.writable
        options.append(
            {
                "id": prof.canonical_name,
                "value": prof.canonical_name,
                "label": (
                    f"{prof.display_label} — telemetry only"
                    if telemetry_only
                    else prof.display_label
                ),
                "generation": prof.hardware_generation,
                "compatible_generations": [
                    prof.hardware_generation,
                    "zendure_cloud",
                ],
                "control_supported": not telemetry_only,
                "auto": False,
                "telemetry_only": telemetry_only,
                "supported_operations": list(prof.supported_operations),
                "power_write_profile": prof.power_write_profile,
                "validation_maturity": prof.validation_status,
                "validation_status": prof.validation_status,
                "energy_class": prof.energy_class,
            }
        )
    return options


__all__ = [
    "WRITE_PROFILE_ZENSDK_PROPERTIES",
    "WRITE_PROFILE_LEGACY_HUB",
    "WRITE_PROFILE_LEGACY_OBJECT",
    "WRITE_PROFILE_TELEMETRY_ONLY",
    "IMPLEMENTED_WRITE_PROFILES",
    "OPERATION_DISCHARGE",
    "OPERATION_IDLE",
    "OPERATION_CHARGE",
    "VALIDATION_EXISTING_SUPPORT",
    "VALIDATION_COMMUNITY_REQUIRED",
    "VALIDATION_DEFERRED",
    "VALIDATION_TELEMETRY_ONLY",
    "CONFIDENCE_EXACT",
    "CONFIDENCE_CANONICAL",
    "CONFIDENCE_AMBIGUOUS",
    "CONFIDENCE_UNKNOWN",
    "CONFIDENCE_CONFLICT",
    "WRITABLE_CONFIDENCES",
    "EVIDENCE_USER_SELECTION",
    "EVIDENCE_EXISTING_CONFIG",
    "EVIDENCE_CLOUD_DEVICE_LIST",
    "EVIDENCE_FULL_REPORT",
    "EVIDENCE_RETAINED_METADATA",
    "EVIDENCE_PRODUCT_KEY",
    "ZendureHardwareProfile",
    "HardwareProfileResolution",
    "HardwareProfileEvidence",
    "HARDWARE_PROFILES",
    "resolve_hardware_profile",
    "resolve_hardware_profile_detail",
    "resolve_hardware_profile_evidence",
    "make_hardware_profile_evidence",
    "hardware_profile_by_name",
    "hardware_profile_matches_generation",
    "hardware_profile_selector_options",
    "operation_for_target",
]

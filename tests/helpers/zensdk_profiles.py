# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A ZenSDK model without an AC charge path, for the tests that need one.

Every catalogued ZenSDK model charges from AC since the 800 Plus does
(2026-12-04). The refusal of a charge command is still a per-model fact on a
write profile those models share, so it is shown on a model that exists only
in the test that registers it.
"""

from dataclasses import replace

from ems.mqtt_control import zendure_profiles

ZENSDK_MODEL_WITHOUT_CHARGE = "solarflow_test_without_charge"


def register_zensdk_model_without_charge(monkeypatch):
    """Register the model for the test's duration and return its canonical name."""

    profile = replace(
        zendure_profiles.HARDWARE_PROFILES["solarflow_800_pro_2"],
        canonical_name=ZENSDK_MODEL_WITHOUT_CHARGE,
        display_label="SolarFlow test model without AC charging",
        aliases=(),
        supports_charge=False,
        charge_evidence=zendure_profiles.CHARGE_EVIDENCE_NONE,
        rated_charge_power_w=0,
    )
    monkeypatch.setitem(zendure_profiles.HARDWARE_PROFILES, ZENSDK_MODEL_WITHOUT_CHARGE, profile)
    monkeypatch.setitem(zendure_profiles._CANONICAL_RAW, ZENSDK_MODEL_WITHOUT_CHARGE, profile)
    return ZENSDK_MODEL_WITHOUT_CHARGE

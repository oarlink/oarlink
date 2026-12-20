# SPDX-License-Identifier: GPL-3.0-only
"""Settings per rowing machine for the flywheel model, from Open Rowing Monitor.

Ported from JaapvanEkris/openrowingmonitor (GPL-3.0) `config/rowerProfiles.js` (main, 0.9.7),
where the community found them; ORM's docs/rower_settings.md explains each setting and how to
find them for a rower that is not listed. The names are ORM's, so its documentation and the
settings people share for it can be used as they are.

A profile only lists what differs from DEFAULT. Topiom_V2 writes "SprocketRadius" with a capital
S, so ORM leaves its sprocket radius at the default; that is kept, because its recording and the
expected results depend on it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

DEFAULT: dict[str, Any] = {
    "numOfImpulsesPerRevolution": 1,
    "sprocketRadius": 7.0,
    "minimumTimeBetweenImpulses": 0.014,
    "maximumTimeBetweenImpulses": 0.5,
    "systematicErrorAgressiveness": 0,
    "systematicErrorNumberOfDatapoints": 1,
    "flankLength": 3,
    "minimumForceBeforeStroke": 20,
    "minimumRecoverySlope": 0,
    "minimumStrokeQuality": 0.34,
    "autoAdjustRecoverySlope": False,
    "autoAdjustRecoverySlopeMargin": 0.05,
    "minimumDriveTime": 0.300,
    "minimumRecoveryTime": 0.900,
    "dragFactor": 1500,
    "autoAdjustDragFactor": False,
    "dragFactorSmoothing": 5,
    "minimumDragQuality": 0.83,
    "flywheelInertia": 0.5,
    "maximumStrokeTimeBeforePause": 6.0,
    "magicConstant": 2.8,
}

PROFILES: dict[str, dict[str, Any]] = {
    "Generic_Air_Rower": {
        "numOfImpulsesPerRevolution": 1,
        "minimumTimeBetweenImpulses": 0.007,
        "sprocketRadius": 1.55,
        "flankLength": 6,
        "minimumForceBeforeStroke": 2,
        "minimumStrokeQuality": 0.6,
        "minimumDriveTime": 0.200,
        "minimumRecoveryTime": 0.600,
        "dragFactor": 108,
        "autoAdjustDragFactor": True,
        "dragFactorSmoothing": 1,
        "minimumDragQuality": 0.97,
        "flywheelInertia": 0.073,
        "maximumStrokeTimeBeforePause": 6.0,
    },
    "Concept2_Model_C": {
        "numOfImpulsesPerRevolution": 3,
        "minimumTimeBetweenImpulses": 0.014,
        "maximumTimeBetweenImpulses": 0.040,
        "sprocketRadius": 1.4,
        "flankLength": 6,
        "systematicErrorAgressiveness": 0.975,
        "systematicErrorNumberOfDatapoints": 260,
        "minimumForceBeforeStroke": 50,
        "minimumRecoverySlope": 0.00070,
        "minimumStrokeQuality": 0.36,
        "autoAdjustRecoverySlope": True,
        "autoAdjustRecoverySlopeMargin": 0.01,
        "minimumDriveTime": 0.400,
        "minimumRecoveryTime": 0.900,
        "dragFactor": 110,
        "autoAdjustDragFactor": True,
        "dragFactorSmoothing": 3,
        "minimumDragQuality": 0.95,
        "flywheelInertia": 0.10148,
        "maximumStrokeTimeBeforePause": 6.0,
        "magicConstant": 2.8,
    },
    "Concept2_RowErg": {
        "numOfImpulsesPerRevolution": 6,
        "minimumTimeBetweenImpulses": 0.005,
        "maximumTimeBetweenImpulses": 0.013125,
        "sprocketRadius": 1.4,
        "flankLength": 12,
        "systematicErrorAgressiveness": 0.975,
        "systematicErrorNumberOfDatapoints": 520,
        "maximumStrokeTimeBeforePause": 6.0,
        "dragFactor": 68,
        "autoAdjustDragFactor": True,
        "minimumDragQuality": 0.85,
        "dragFactorSmoothing": 3,
        "minimumStrokeQuality": 0.26,
        "minimumForceBeforeStroke": 22,
        "minimumRecoverySlope": 0.00070,
        "autoAdjustRecoverySlope": True,
        "autoAdjustRecoverySlopeMargin": 0.0045,
        "minimumDriveTime": 0.50,
        "minimumRecoveryTime": 0.90,
        "flywheelInertia": 0.101545,
        "magicConstant": 2.8,
    },
    "DKN_R320": {
        "numOfImpulsesPerRevolution": 1,
        "flywheelInertia": 0.94,
        "dragFactor": 8522,
    },
    "ForceUSA_R3": {
        "numOfImpulsesPerRevolution": 6,
        "minimumTimeBetweenImpulses": 0.005,
        "maximumTimeBetweenImpulses": 0.022,
        "flywheelInertia": 0.1015,
        "flankLength": 10,
        "dragFactor": 135,
        "autoAdjustDragFactor": True,
        "sprocketRadius": 1.5,
        "minimumStrokeQuality": 0.50,
        "minimumRecoverySlope": 0.00070,
        "autoAdjustRecoverySlope": True,
        "autoAdjustRecoverySlopeMargin": 0.035,
        "minimumForceBeforeStroke": 20,
        "minimumDriveTime": 0.46,
        "minimumRecoveryTime": 0.80,
        "minimumDragQuality": 0.83,
        "dragFactorSmoothing": 3,
        "maximumStrokeTimeBeforePause": 4,
    },
    "KayakFirst_Blue": {
        "numOfImpulsesPerRevolution": 6,
        "minimumTimeBetweenImpulses": 0.005,
        "maximumTimeBetweenImpulses": 0.0145,
        "sprocketRadius": 2.7,
        "maximumStrokeTimeBeforePause": 7.0,
        "dragFactor": 40,
        "autoAdjustDragFactor": True,
        "minimumDragQuality": 0.736,
        "dragFactorSmoothing": 4,
        "flankLength": 12,
        "minimumForceBeforeStroke": 1,
        "minimumDriveTime": 0.145,
        "minimumRecoveryTime": 0.17,
        "flywheelInertia": 0.039,
        "magicConstant": 3.45,
    },
    "Merach_R50": {
        "numOfImpulsesPerRevolution": 1,
        "minimumTimeBetweenImpulses": 0.03,
        "maximumTimeBetweenImpulses": 0.08,
        "sprocketRadius": 1.43,
        "flankLength": 4,
        "systematicErrorAgressiveness": 0,
        "systematicErrorNumberOfDatapoints": 0,
        "minimumStrokeQuality": 0.3,
        "minimumRecoverySlope": 0.0,
        "autoAdjustRecoverySlope": True,
        "autoAdjustRecoverySlopeMargin": 0.05,
        "minimumForceBeforeStroke": 25,
        "flywheelInertia": 0.105,
        "dragFactor": 107,
        "autoAdjustDragFactor": True,
        "minimumDragQuality": 0.85,
        "dragFactorSmoothing": 3,
        "minimumDriveTime": 0.50,
        "minimumRecoveryTime": 0.90,
        "maximumStrokeTimeBeforePause": 6.0,
        "magicConstant": 2.8,
    },
    "NordicTrack_RX800": {
        "numOfImpulsesPerRevolution": 4,
        "minimumTimeBetweenImpulses": 0.005,
        "maximumTimeBetweenImpulses": 0.045,
        "sprocketRadius": 3.0,
        "autoAdjustDragFactor": True,
        "minimumDragQuality": 0.83,
        "dragFactorSmoothing": 3,
        "flywheelInertia": 0.180,
        "dragFactor": 225,
        "flankLength": 7,
        "minimumStrokeQuality": 0.34,
        "minimumRecoverySlope": 0,
        "autoAdjustRecoverySlope": True,
        "autoAdjustRecoverySlopeMargin": 0.14,
        "minimumForceBeforeStroke": 35,
        "minimumDriveTime": 0.30,
        "minimumRecoveryTime": 0.60,
    },
    "Oartec_Slider": {
        "numOfImpulsesPerRevolution": 3,
        "sprocketRadius": 1.4148,
        "minimumTimeBetweenImpulses": 0.01,
        "maximumTimeBetweenImpulses": 0.06,
        "flankLength": 6,
        "systematicErrorAgressiveness": 0.975,
        "systematicErrorNumberOfDatapoints": 220,
        "minimumForceBeforeStroke": 10,
        "minimumRecoverySlope": 0,
        "minimumStrokeQuality": 0.33,
        "autoAdjustRecoverySlope": True,
        "autoAdjustRecoverySlopeMargin": 0.05,
        "minimumDriveTime": 0.300,
        "minimumRecoveryTime": 0.900,
        "dragFactor": 150,
        "autoAdjustDragFactor": True,
        "dragFactorSmoothing": 3,
        "minimumDragQuality": 0.9,
        "flywheelInertia": 0.1057,
        "maximumStrokeTimeBeforePause": 6.0,
        "magicConstant": 2.8,
    },
    "Schwinn_Windrigger": {
        "numOfImpulsesPerRevolution": 1,
        "minimumTimeBetweenImpulses": 0.03,
        "maximumTimeBetweenImpulses": 0.3,
        "sprocketRadius": 1.57,
        "flankLength": 3,
        "minimumForceBeforeStroke": 30,
        "minimumStrokeQuality": 0.20,
        "minimumRecoverySlope": 0.0,
        "autoAdjustRecoverySlope": True,
        "autoAdjustRecoverySlopeMargin": 0.1,
        "dragFactor": 100,
        "autoAdjustDragFactor": True,
        "dragFactorSmoothing": 3,
        "minimumDragQuality": 0.85,
        "minimumDriveTime": 0.300,
        "minimumRecoveryTime": 0.900,
        "flywheelInertia": 0.08,
        "maximumStrokeTimeBeforePause": 6.0,
        "magicConstant": 2.8,
    },
    "Sportstech_WRX700": {
        "numOfImpulsesPerRevolution": 2,
        "minimumTimeBetweenImpulses": 0.005,
        "maximumTimeBetweenImpulses": 0.5,
        "minimumRecoverySlope": 0,
        "flywheelInertia": 0.72,
        "dragFactor": 32000,
    },
    "Theoretical_Model": {
        "numOfImpulsesPerRevolution": 6,
        "minimumTimeBetweenImpulses": 0.005,
        "maximumTimeBetweenImpulses": 0.01375,
        "sprocketRadius": 1.415,
        "dragFactor": 68,
        "autoAdjustDragFactor": True,
        "minimumDragQuality": 0.85,
        "dragFactorSmoothing": 3,
        "flankLength": 12,
        "systematicErrorAgressiveness": 1,
        "systematicErrorNumberOfDatapoints": 520,
        "minimumStrokeQuality": 0.34,
        "minimumForceBeforeStroke": 17.5,
        "minimumRecoverySlope": 0.00070,
        "autoAdjustRecoverySlope": True,
        "autoAdjustRecoverySlopeMargin": 0.0045,
        "minimumDriveTime": 0.50,
        "minimumRecoveryTime": 0.90,
        "maximumStrokeTimeBeforePause": 6.0,
        "flywheelInertia": 0.1001,
        "magicConstant": 2.8,
    },
    "Topiom_V2": {
        "numOfImpulsesPerRevolution": 1,
        "minimumTimeBetweenImpulses": 0.2,
        "maximumTimeBetweenImpulses": 0.6,
        "SprocketRadius": 5,
        "minimumForceBeforeStroke": 80,
        "minimumRecoverySlope": 0,
        "minimumRecoveryTime": 0.3,
        "dragFactor": 23000,
        "flywheelInertia": 0.8,
    },
    "virtufit": {
        "numOfImpulsesPerRevolution": 4,
        "minimumTimeBetweenImpulses": 0.007,
        "dragFactor": 380,
        "autoAdjustDragFactor": True,
        "minimumDragQuality": 0.93,
        "autoAdjustRecoverySlope": True,
        "autoAdjustRecoverySlopeMargin": 0.5,
        "minimumForceBeforeStroke": 10,
        "flankLength": 4,
        "minimumDriveTime": 0.30,
        "minimumRecoveryTime": 0.020,
        "flywheelInertia": 0.015,
        "maximumStrokeTimeBeforePause": 10.0,
    },
}


def parse_settings(text: str) -> dict[str, Any]:
    """Own values from the settings file: "flywheelInertia=0.1, autoAdjustDragFactor=true"."""
    values: dict[str, Any] = {}
    for part in text.replace(";", ",").split(","):
        if not part.strip():
            continue
        key, sep, raw = part.partition("=")
        key, raw = key.strip(), raw.strip()
        if not sep or key not in DEFAULT:
            raise ValueError(
                f"flywheel.rower_settings: {part.strip()!r} is not name=value with one of ORM's names"
            )
        if isinstance(DEFAULT[key], bool):
            if raw.lower() not in ("true", "false"):
                raise ValueError(f"flywheel.rower_settings: {key} must be true or false")
            values[key] = raw.lower() == "true"
        else:
            try:
                number = float(raw)
            except ValueError:
                raise ValueError(f"flywheel.rower_settings: {key} must be a number") from None
            if number != number or number in (float("inf"), float("-inf")):
                raise ValueError(f"flywheel.rower_settings: {key} must be a number")
            values[key] = number
    return values


def rower_settings(profile: str, overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """DEFAULT, then the profile, then the user's own values (ORM's names)."""
    if profile != "DEFAULT" and profile not in PROFILES:
        raise ValueError(f"unknown rower profile {profile!r}; known: DEFAULT, {', '.join(PROFILES)}")
    settings = dict(DEFAULT)
    settings.update(PROFILES.get(profile, {}))
    for key, value in (overrides or {}).items():
        if key not in DEFAULT:
            raise ValueError(f"unknown flywheel setting {key!r}")
        if isinstance(DEFAULT[key], bool) != isinstance(value, bool) or not isinstance(
            value, bool | int | float
        ):
            raise ValueError(f"flywheel setting {key} has the wrong type")
        settings[key] = value
    return settings

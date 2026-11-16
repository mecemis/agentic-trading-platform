"""Calibrated probability layer — applied only when an artifact has earned it.

The engine has two modes and is explicit about which one it is in:

* **Heuristic** (the default, and where it stays until the calibration study
  passes its gates). ``logic`` produces a bounded score that *orders* symbols.
  The API reports ``calibrated: false`` and no probability. An ordering is a
  useful thing; calling it "a 34% chance" without having measured one would not
  be.
* **Calibrated.** A versioned artifact produced by
  ``scripts/research/2026-08-squeeze-calibration/`` supplies logistic
  coefficients plus an isotonic calibration table per direction and horizon.
  The same feature vector then yields a probability alongside the measured base
  rate, so the reader can see the lift rather than infer it.

The artifact is loaded from disk once and cached. A missing artifact is the
normal state, not an error — the whole surface is designed to be useful without
one, and the pre-registration brief (§6) commits to shipping the feature even if
the gates fail. A *malformed* artifact is different and is refused loudly:
silently degrading to heuristic after someone thought they deployed a model is
how a calibration quietly stops applying.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ARTIFACT_DIR = Path(__file__).parent / "artifacts"

#: Horizons the model is fitted for, in hours.
HORIZONS: tuple[int, ...] = (24, 72)

#: How far past the declared support an input must sit before the prediction is
#: called extrapolated, as a fraction of the support's own width.
#:
#: Clamping and flagging are deliberately separated. The support is p1/p99 of
#: the training data, so 2% of the TRAINING set already sits outside it — any
#: live distribution overlapping the training one crosses that boundary
#: constantly. Flagging on every crossing marked 82% of the live scan as
#: extrapolated, and a warning that fires on four rows out of five is one the
#: reader learns to skip. Clamping still happens at the exact bound (that is
#: numerical safety); the flag is a claim about trustworthiness and only fires
#: when the excursion is material.
EXTRAPOLATION_MARGIN = 0.25


class SqueezeModelError(RuntimeError):
    """An artifact exists but cannot be used (maps to HTTP 500 at startup)."""


@dataclass(frozen=True)
class Prediction:
    """A probability plus whether it required extrapolating past the fit."""

    probability: float
    #: True when any feature was outside the training range and got clamped.
    extrapolated: bool
    #: Which features were out of range — the reason, not just the flag.
    clamped_features: tuple[str, ...]


@dataclass(frozen=True)
class CalibratedHead:
    """One (direction, horizon) head: logistic weights + isotonic calibration."""

    intercept: float
    weights: dict[str, float]
    #: Ascending (raw_probability, calibrated_probability) breakpoints.
    calibration: tuple[tuple[float, float], ...]
    base_rate: float
    #: Training-set [p1, p99] per feature. Empty for artifacts predating the
    #: out-of-distribution guard, which then behaves as before.
    feature_ranges: dict[str, tuple[float, float]] = field(default_factory=dict)

    def predict(self, features: dict[str, float | None]) -> Prediction:
        """Calibrated probability for one feature vector.

        Two guards, both load-bearing:

        **Missing features contribute nothing** rather than defaulting to zero
        after standardisation — a symbol whose positioning feed is briefly
        absent should lose that evidence, not be scored as if the evidence said
        "average".

        **Out-of-range features are clamped, and MATERIALLY out-of-range ones
        are flagged.** The model was fitted on 7 major symbols and is applied to
        ~120, including thin listings whose volatility and turnover sit well
        outside anything it ever saw. Extrapolating a logistic past its support
        produces confident nonsense — TUT-USDT with atr_pct 4.84 against a
        training p99 of 3.56 was reading 38% against an 8.4% base rate.

        Every out-of-range value is clamped to the bound (numerical safety), but
        only excursions beyond ``EXTRAPOLATION_MARGIN`` raise the flag. See that
        constant for why the two are separated.
        """
        logit = self.intercept
        clamped: list[str] = []
        for name, weight in self.weights.items():
            value = features.get(name)
            if value is None:
                continue
            bounds = self.feature_ranges.get(name)
            if bounds is not None:
                low, high = bounds
                span = high - low
                margin = abs(span) * EXTRAPOLATION_MARGIN
                if value < low - margin or value > high + margin:
                    clamped.append(name)
                value = min(max(value, low), high)
            logit += weight * value
        raw = 1.0 / (1.0 + _exp_neg(logit))
        return Prediction(
            probability=self._calibrate(raw),
            extrapolated=bool(clamped),
            clamped_features=tuple(sorted(clamped)),
        )

    def _calibrate(self, raw: float) -> float:
        """Piecewise-linear interpolation over the isotonic breakpoints."""
        points = self.calibration
        if not points:
            return raw
        if raw <= points[0][0]:
            return points[0][1]
        if raw >= points[-1][0]:
            return points[-1][1]
        for (x0, y0), (x1, y1) in zip(points, points[1:], strict=False):
            if x0 <= raw <= x1:
                if x1 == x0:
                    return y1
                return y0 + (y1 - y0) * (raw - x0) / (x1 - x0)
        return raw


@dataclass(frozen=True)
class SqueezeModel:
    """A loaded artifact: one head per (direction, horizon)."""

    version: str
    heads: dict[tuple[str, int], CalibratedHead]

    def probabilities(self, features: dict[str, float | None], *, direction: str) -> dict[int, Prediction]:
        """Calibrated prediction per horizon for one direction."""
        out: dict[int, Prediction] = {}
        for horizon in HORIZONS:
            head = self.heads.get((direction, horizon))
            if head is not None:
                out[horizon] = head.predict(features)
        return out

    def base_rate(self, *, direction: str, horizon: int) -> float | None:
        head = self.heads.get((direction, horizon))
        return None if head is None else head.base_rate


def _exp_neg(x: float) -> float:
    """exp(-x), saturating instead of overflowing on extreme logits."""
    import math

    if x < -700.0:  # exp(700) is near the float64 ceiling
        return float("inf")
    if x > 700.0:
        return 0.0
    return math.exp(-x)


def _parse_head(payload: dict[str, Any]) -> CalibratedHead:
    weights = payload["weights"]
    if not isinstance(weights, dict):
        raise SqueezeModelError("head 'weights' must be an object")
    calibration = tuple((float(x), float(y)) for x, y in payload.get("calibration", []))
    if any(b[0] < a[0] for a, b in zip(calibration, calibration[1:], strict=False)):
        raise SqueezeModelError("calibration breakpoints must be ascending in raw probability")
    ranges_raw = payload.get("feature_ranges") or {}
    if not isinstance(ranges_raw, dict):
        raise SqueezeModelError("head 'feature_ranges' must be an object")
    feature_ranges = {str(k): (float(v[0]), float(v[1])) for k, v in ranges_raw.items()}
    return CalibratedHead(
        intercept=float(payload["intercept"]),
        weights={str(k): float(v) for k, v in weights.items()},
        calibration=calibration,
        base_rate=float(payload["base_rate"]),
        feature_ranges=feature_ranges,
    )


def load_model(directory: Path | None = None) -> SqueezeModel | None:
    """Load the newest artifact, or None when none is deployed.

    None is the expected, supported state. Raises only when an artifact is
    present but unusable — that is a deployment mistake and must not be
    swallowed into a silent heuristic downgrade.
    """
    artifact_dir = directory or ARTIFACT_DIR
    if not artifact_dir.is_dir():
        return None
    candidates = sorted(artifact_dir.glob("squeeze_model_*.json"))
    if not candidates:
        return None

    path = candidates[-1]
    try:
        payload = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise SqueezeModelError(f"squeeze model artifact {path.name} is unreadable: {exc}") from exc

    try:
        heads = {(str(head["direction"]), int(head["horizon_hours"])): _parse_head(head) for head in payload["heads"]}
        version = str(payload["version"])
    except (KeyError, TypeError, ValueError) as exc:
        raise SqueezeModelError(f"squeeze model artifact {path.name} is malformed: {exc}") from exc

    if not heads:
        raise SqueezeModelError(f"squeeze model artifact {path.name} declares no heads")
    return SqueezeModel(version=version, heads=heads)

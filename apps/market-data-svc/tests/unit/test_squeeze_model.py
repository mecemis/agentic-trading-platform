"""Unit tests for the calibrated-probability layer.

The behaviours worth pinning are the ones that decide whether a probability
shown to an operator means anything:

* **Absent artifact is normal, malformed artifact is not.** The feature ships
  without a model (brief §6 commits to that). But an artifact that is present
  and broken must raise, because silently falling back to heuristic after
  someone believed they deployed a model is how a calibration stops applying
  without anyone noticing.
* **Missing features drop out; they do not become zero.** A symbol whose
  positioning feed is briefly absent should lose that evidence, not be scored
  as though the evidence said "average".
* **Isotonic interpolation** clamps outside its breakpoints instead of
  extrapolating into nonsense.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from market_data_svc.squeeze.model import (
    CalibratedHead,
    SqueezeModelError,
    load_model,
)


def _artifact(tmp_path: Path, payload: dict) -> Path:
    (tmp_path / "squeeze_model_v1.json").write_text(json.dumps(payload))
    return tmp_path


def _valid_payload() -> dict:
    return {
        "version": "v1",
        "heads": [
            {
                "direction": "short",
                "horizon_hours": 24,
                "intercept": -2.0,
                "weights": {"oi_z": 0.5, "funding_z": -0.3},
                "calibration": [[0.0, 0.0], [0.5, 0.2], [1.0, 0.6]],
                "base_rate": 0.04,
            }
        ],
    }


# --- loading ----------------------------------------------------------------


@pytest.mark.unit
def test_missing_directory_is_not_an_error() -> None:
    assert load_model(Path("/nonexistent/squeeze/artifacts")) is None


@pytest.mark.unit
def test_empty_directory_is_not_an_error(tmp_path: Path) -> None:
    assert load_model(tmp_path) is None


@pytest.mark.unit
def test_valid_artifact_loads(tmp_path: Path) -> None:
    model = load_model(_artifact(tmp_path, _valid_payload()))
    assert model is not None
    assert model.version == "v1"
    assert model.base_rate(direction="short", horizon=24) == pytest.approx(0.04)
    assert model.base_rate(direction="long", horizon=24) is None


@pytest.mark.unit
def test_unreadable_artifact_raises_rather_than_degrading(tmp_path: Path) -> None:
    (tmp_path / "squeeze_model_v1.json").write_text("{not json")
    with pytest.raises(SqueezeModelError, match="unreadable"):
        load_model(tmp_path)


@pytest.mark.unit
@pytest.mark.parametrize(
    "mutation",
    [
        lambda p: p.pop("version"),
        lambda p: p["heads"][0].pop("intercept"),
        lambda p: p["heads"][0].pop("base_rate"),
        lambda p: p["heads"].__setitem__(0, {"direction": "short"}),
    ],
)
def test_malformed_artifact_raises(tmp_path: Path, mutation) -> None:
    payload = _valid_payload()
    mutation(payload)
    with pytest.raises(SqueezeModelError, match="malformed"):
        load_model(tmp_path / "x" if False else _artifact(tmp_path, payload))


@pytest.mark.unit
def test_artifact_with_no_heads_raises(tmp_path: Path) -> None:
    payload = _valid_payload()
    payload["heads"] = []
    with pytest.raises(SqueezeModelError, match="no heads"):
        load_model(_artifact(tmp_path, payload))


@pytest.mark.unit
def test_non_monotone_calibration_is_rejected(tmp_path: Path) -> None:
    payload = _valid_payload()
    payload["heads"][0]["calibration"] = [[0.0, 0.0], [0.8, 0.3], [0.5, 0.5]]
    with pytest.raises(SqueezeModelError, match="ascending"):
        load_model(_artifact(tmp_path, payload))


# --- prediction -------------------------------------------------------------


def _head(**overrides) -> CalibratedHead:
    kwargs = {
        "intercept": 0.0,
        "weights": {"a": 1.0, "b": 2.0},
        "calibration": (),
        "base_rate": 0.05,
    }
    kwargs.update(overrides)
    return CalibratedHead(**kwargs)  # type: ignore[arg-type]


@pytest.mark.unit
def test_missing_feature_contributes_nothing() -> None:
    """Absent evidence must not be imputed as an average-valued feature."""
    head = _head()
    both = head.predict({"a": 1.0, "b": 1.0}).probability
    only_a = head.predict({"a": 1.0, "b": None}).probability
    a_alone = head.predict({"a": 1.0}).probability
    assert only_a == a_alone  # None and absent behave identically
    assert only_a != both


@pytest.mark.unit
def test_logistic_is_monotone_in_a_positive_weight() -> None:
    head = _head(weights={"a": 1.0})
    assert (
        head.predict({"a": -2.0}).probability
        < head.predict({"a": 0.0}).probability
        < head.predict({"a": 2.0}).probability
    )


@pytest.mark.unit
def test_extreme_logits_saturate_instead_of_overflowing() -> None:
    head = _head(weights={"a": 1.0})
    assert head.predict({"a": 10_000.0}).probability == pytest.approx(1.0)
    assert head.predict({"a": -10_000.0}).probability == pytest.approx(0.0)


@pytest.mark.unit
def test_calibration_interpolates_between_breakpoints() -> None:
    head = _head(intercept=0.0, weights={}, calibration=((0.0, 0.0), (1.0, 0.5)))
    # Raw probability at logit 0 is exactly 0.5 → halfway along the segment.
    assert head.predict({}).probability == pytest.approx(0.25)


@pytest.mark.unit
def test_calibration_clamps_outside_its_range() -> None:
    head = _head(weights={"a": 1.0}, calibration=((0.4, 0.10), (0.6, 0.20)))
    assert head.predict({"a": -50.0}).probability == pytest.approx(0.10)
    assert head.predict({"a": 50.0}).probability == pytest.approx(0.20)


@pytest.mark.unit
def test_no_calibration_table_passes_the_raw_probability_through() -> None:
    head = _head(weights={}, calibration=())
    assert head.predict({}).probability == pytest.approx(0.5)


# --- out-of-distribution guard ----------------------------------------------


@pytest.mark.unit
def test_in_range_features_are_not_flagged() -> None:
    head = _head(weights={"a": 1.0}, feature_ranges={"a": (0.0, 10.0)})
    result = head.predict({"a": 5.0})
    assert result.extrapolated is False
    assert result.clamped_features == ()


@pytest.mark.unit
def test_out_of_range_features_are_clamped_and_flagged() -> None:
    """The fit covers 7 majors; the scan covers ~120 symbols. Pushing a
    logistic past its support produces confident nonsense, so the input is
    bounded AND the caller is told the number is extrapolated."""
    head = _head(weights={"a": 1.0}, feature_ranges={"a": (0.0, 10.0)})
    far = head.predict({"a": 1000.0})
    at_bound = head.predict({"a": 10.0})
    assert far.extrapolated is True
    assert far.clamped_features == ("a",)
    # Clamped, so the wild input cannot produce a wilder probability.
    assert far.probability == pytest.approx(at_bound.probability)


@pytest.mark.unit
def test_clamping_applies_to_the_low_side_too() -> None:
    head = _head(weights={"a": 1.0}, feature_ranges={"a": (2.0, 10.0)})
    result = head.predict({"a": -50.0})
    assert result.extrapolated is True
    assert result.probability == pytest.approx(head.predict({"a": 2.0}).probability)


@pytest.mark.unit
def test_a_head_without_ranges_behaves_as_before() -> None:
    """Artifacts predating the guard must keep working, unflagged."""
    head = _head(weights={"a": 1.0})
    result = head.predict({"a": 1000.0})
    assert result.extrapolated is False


@pytest.mark.unit
def test_feature_ranges_round_trip_through_the_artifact(tmp_path: Path) -> None:
    payload = _valid_payload()
    payload["heads"][0]["feature_ranges"] = {"oi_z": [-3.0, 4.0]}
    model = load_model(_artifact(tmp_path, payload))
    assert model is not None
    assert model.heads[("short", 24)].feature_ranges == {"oi_z": (-3.0, 4.0)}


@pytest.mark.unit
def test_marginal_excursions_are_clamped_but_not_flagged() -> None:
    """The support is p1/p99, so 2% of the TRAINING data already sits outside
    it. Flagging every crossing marked 82% of the live scan as extrapolated —
    a warning that fires on four rows in five is one the reader learns to skip.
    """
    head = _head(weights={"a": 1.0}, feature_ranges={"a": (0.0, 10.0)})
    # 10.5 is outside [0, 10] but well inside the 25% margin (span 10 -> 2.5).
    marginal = head.predict({"a": 10.5})
    assert marginal.extrapolated is False
    # Still clamped, so the value cannot drive the logit past the support.
    assert marginal.probability == pytest.approx(head.predict({"a": 10.0}).probability)


@pytest.mark.unit
def test_material_excursions_are_flagged() -> None:
    head = _head(weights={"a": 1.0}, feature_ranges={"a": (0.0, 10.0)})
    assert head.predict({"a": 13.0}).extrapolated is True  # beyond 10 + 2.5
    assert head.predict({"a": -3.0}).extrapolated is True  # beyond 0 - 2.5

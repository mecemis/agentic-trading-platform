"""Judge-human agreement: Cohen's kappa with a bootstrap interval, and where they disagree."""

from __future__ import annotations

import pytest
from platform_rag.agreement import cohen_kappa, confusion, kappa_interval

pytestmark = pytest.mark.unit


def test_identical_labels_agree_perfectly() -> None:
    assert cohen_kappa(["a", "b", "a"], ["a", "b", "a"]) == 1.0


def test_kappa_discounts_chance_agreement() -> None:
    # observed 3/4, chance 1/2 -> (0.75 - 0.5) / (1 - 0.5)
    assert cohen_kappa(["y", "y", "n", "n"], ["y", "n", "n", "n"]) == pytest.approx(0.5)


def test_kappa_is_undefined_when_both_raters_use_one_class() -> None:
    assert cohen_kappa(["y", "y"], ["y", "y"]) is None


def test_lengths_must_match() -> None:
    with pytest.raises(ValueError):
        cohen_kappa(["y"], ["y", "n"])


def test_confusion_counts_human_rows_against_judge_columns() -> None:
    table = confusion(["y", "y", "n"], ["y", "n", "n"])

    assert table == {("y", "y"): 1, ("y", "n"): 1, ("n", "n"): 1}


def test_kappa_interval_brackets_the_point_estimate() -> None:
    human = ["y", "n"] * 20
    judge = ["y", "n"] * 18 + ["n", "y"] * 2

    interval = kappa_interval(human, judge)

    assert interval is not None
    assert interval.low <= interval.mean <= interval.high
    assert interval.mean == pytest.approx(cohen_kappa(human, judge))

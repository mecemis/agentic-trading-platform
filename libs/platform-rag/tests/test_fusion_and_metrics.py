"""Reciprocal rank fusion, retrieval metrics at document level, and bootstrap intervals."""

from __future__ import annotations

import math

import pytest
from platform_rag.fusion import reciprocal_rank_fusion
from platform_rag.metrics import score_ranking
from platform_rag.stats import bootstrap_mean, paired_bootstrap

pytestmark = pytest.mark.unit


def test_rrf_rewards_items_ranked_well_by_both_lists() -> None:
    fused = reciprocal_rank_fusion([["a", "b", "c"], ["b", "c", "a"]], k=60)

    assert [item for item, _ in fused] == ["b", "a", "c"]
    assert fused[0][1] == pytest.approx(1 / 62 + 1 / 61)


def test_rrf_keeps_items_found_by_only_one_list() -> None:
    fused = reciprocal_rank_fusion([["a"], ["z"]], k=60)

    assert {item for item, _ in fused} == {"a", "z"}


def test_metrics_count_each_gold_document_once_even_when_split_over_chunks() -> None:
    # Ranked chunks, each listing the documents it covers; gold = {d1, d2}
    ranking = [("x",), ("d1",), ("d1",), ("d2", "y")]

    scores = score_ranking(ranking, gold={"d1", "d2"}, k=4)

    assert scores.recall == 1.0
    assert scores.mrr == 0.5
    dcg = 1 / math.log2(3) + 1 / math.log2(5)
    idcg = 1 / math.log2(2) + 1 / math.log2(3)
    assert scores.ndcg == pytest.approx(dcg / idcg)
    assert scores.hit == 1.0


def test_metrics_only_look_at_the_top_k() -> None:
    scores = score_ranking([("x",), ("y",), ("d1",)], gold={"d1"}, k=2)

    assert (scores.recall, scores.mrr, scores.ndcg, scores.hit) == (0.0, 0.0, 0.0, 0.0)


def test_metrics_reject_an_empty_gold_set() -> None:
    with pytest.raises(ValueError, match="gold"):
        score_ranking([("x",)], gold=set(), k=1)


def test_bootstrap_interval_contains_the_mean_and_is_reproducible() -> None:
    values = [0.0, 1.0] * 50

    first = bootstrap_mean(values, seed=7)
    second = bootstrap_mean(values, seed=7)

    assert first == second
    assert first.low < first.mean == 0.5 < first.high
    assert first.high - first.low < 0.25


def test_paired_bootstrap_sees_a_consistent_gain_as_significant() -> None:
    baseline = [0.0, 1.0] * 50
    better = [1.0, 1.0] * 50

    diff = paired_bootstrap(better, baseline, seed=7)

    assert diff.mean == pytest.approx(0.5)
    assert diff.low > 0


def test_paired_bootstrap_requires_the_same_questions() -> None:
    with pytest.raises(ValueError, match="same"):
        paired_bootstrap([1.0], [1.0, 0.0])

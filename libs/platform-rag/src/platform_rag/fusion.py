"""Reciprocal rank fusion: combine rankings by rank, not by incomparable raw scores."""

from __future__ import annotations

from collections.abc import Hashable, Sequence
from typing import TypeVar

T = TypeVar("T", bound=Hashable)

DEFAULT_RRF_K = 60


def reciprocal_rank_fusion(rankings: Sequence[Sequence[T]], k: int = DEFAULT_RRF_K) -> list[tuple[T, float]]:
    """Score each item by the sum of ``1 / (k + rank)`` over the rankings that contain it."""
    scores: dict[T, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1 / (k + rank)
    return sorted(scores.items(), key=lambda pair: -pair[1])

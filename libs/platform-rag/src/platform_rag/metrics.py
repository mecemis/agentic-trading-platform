"""Retrieval metrics at document level.

The retriever returns chunks; a chunk covers one or more documents, and the
golden set labels documents. A gold document split across three chunks counts
once, so a chunking variant cannot inflate its score by repeating the same unit.
"""

from __future__ import annotations

import math
from collections.abc import Sequence, Set
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RankScores:
    recall: float
    mrr: float
    ndcg: float
    hit: float


def score_ranking(ranking: Sequence[Sequence[str]], gold: Set[str], k: int) -> RankScores:
    """Score the top ``k`` chunks (each given as the document ids it covers) against ``gold``."""
    if not gold:
        raise ValueError("gold must name at least one document")
    found: set[str] = set()
    first_rank = 0
    dcg = 0.0
    for rank, doc_ids in enumerate(ranking[:k], start=1):
        new = (set(doc_ids) & gold) - found
        if set(doc_ids) & gold and not first_rank:
            first_rank = rank
        if new:
            dcg += 1 / math.log2(rank + 1)
            found |= new
    ideal = sum(1 / math.log2(rank + 1) for rank in range(1, min(len(gold), k) + 1))
    return RankScores(
        recall=len(found) / len(gold),
        mrr=1 / first_rank if first_rank else 0.0,
        ndcg=dcg / ideal,
        hit=1.0 if first_rank else 0.0,
    )

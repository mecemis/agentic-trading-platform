"""Okapi BM25 over pre-tokenized documents (Lucene's non-negative IDF variant)."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence


class BM25Index:
    def __init__(self, documents: Sequence[Sequence[str]], *, k1: float = 1.5, b: float = 0.75) -> None:
        self._k1 = k1
        self._b = b
        self._lengths = [len(doc) for doc in documents]
        self._avg_length = (sum(self._lengths) / len(documents)) if documents else 0.0
        self._postings: dict[str, list[tuple[int, int]]] = {}
        for index, doc in enumerate(documents):
            for term, freq in Counter(doc).items():
                self._postings.setdefault(term, []).append((index, freq))
        count = len(documents)
        self._idf = {
            term: math.log(1 + (count - len(postings) + 0.5) / (len(postings) + 0.5))
            for term, postings in self._postings.items()
        }

    def search(self, query: Sequence[str], k: int) -> list[tuple[int, float]]:
        """Top ``k`` (document index, score) pairs; documents sharing no term are not returned."""
        scores: dict[int, float] = {}
        for term in set(query):
            for index, freq in self._postings.get(term, ()):
                norm = self._k1 * (1 - self._b + self._b * self._lengths[index] / self._avg_length)
                scores[index] = scores.get(index, 0.0) + self._idf[term] * freq * (self._k1 + 1) / (freq + norm)
        return sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:k]

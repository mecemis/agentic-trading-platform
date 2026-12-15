"""Agreement between two raters (a person and the judge, or the same person now and later).

Cohen's kappa corrects raw agreement for the agreement two raters would reach
by chance given how often each uses each class. The interval comes from a
percentile bootstrap over the rated items.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

import numpy as np

from platform_rag.stats import DEFAULT_CONFIDENCE, DEFAULT_RESAMPLES, Interval


def cohen_kappa(first: Sequence[str], second: Sequence[str]) -> float | None:
    """None when chance agreement is total (both raters used a single class), where kappa is undefined."""
    if len(first) != len(second):
        raise ValueError("both raters must rate the same items")
    if not first:
        return None
    n = len(first)
    observed = sum(a == b for a, b in zip(first, second, strict=True)) / n
    counts_a, counts_b = Counter(first), Counter(second)
    chance = sum(counts_a[c] * counts_b[c] for c in counts_a.keys() | counts_b.keys()) / (n * n)
    if chance == 1:
        return None
    return (observed - chance) / (1 - chance)


def confusion(rows: Sequence[str], columns: Sequence[str]) -> dict[tuple[str, str], int]:
    return dict(Counter(zip(rows, columns, strict=True)))


def kappa_interval(
    first: Sequence[str],
    second: Sequence[str],
    *,
    resamples: int = DEFAULT_RESAMPLES,
    confidence: float = DEFAULT_CONFIDENCE,
    seed: int = 0,
) -> Interval | None:
    point = cohen_kappa(first, second)
    if point is None:
        return None
    rng = np.random.default_rng(seed)
    n = len(first)
    samples = []
    for idx in rng.integers(0, n, size=(resamples, n)):
        value = cohen_kappa([first[i] for i in idx], [second[i] for i in idx])
        if value is not None:
            samples.append(value)
    tail = (1 - confidence) / 2
    low, high = np.quantile(samples, [tail, 1 - tail])
    return Interval(point, float(low), float(high))

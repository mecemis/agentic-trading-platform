"""Turning raw factors into comparable scores.

The arithmetic is standard — winsorise, z-score, average, weight — and every
step of it has a decision in it that changes what the screen says.

**Winsorise before standardising.** One company with a 4000% earnings yield (a
tiny denominator, not a bargain) drags the mean and inflates the standard
deviation enough to compress everyone else into a narrow band around zero. The
1st and 99th percentiles are clipped rather than dropped: an extreme value is
usually still a genuine extreme, it just should not set the scale.

A percentile alone is not enough in a small cohort. At the 99th percentile of
twelve companies the clip lands on the largest value, so nothing is clipped and
the outlier sets the scale exactly as if there were no winsorising — which is
precisely the cohort size where a single extreme does the most damage. So at
least one observation is trimmed from each tail whenever the cohort is large
enough to spare it.

**Standardise inside a cohort.** A bank's price-to-book against a software
company's is not a comparison. But a four-member sector produces z-scores that
are noise dressed as signal, so a small cohort falls back to the whole market and
the row records which happened.

**A block needs corroboration.** The value block averages five different yields
precisely because any one of them is fragile — one-off items move earnings,
capital structure moves book value, and every sector has a measure that flatters
it. A block score computed from a single surviving factor throws that away and
reports the fragile number with the confidence of a composite. The first US run
ranked two companies first and third on a value block that was nothing but
price-to-book, so a minimum applies.

**A missing factor is skipped, not zeroed.** Zero is the cohort mean — "exactly
average" — which is a claim. Averaging over what is present says only what was
measured. A block with nothing in it is None, and the composite renormalises over
the blocks that exist rather than treating an absent block as average.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

#: Below this, a sector's z-scores describe the noise in a handful of companies
#: rather than a distribution. Chosen to be strict enough that a cohort has a
#: meaningful shape and loose enough that BIST's smaller sectors survive.
MIN_COHORT_SIZE = 12

#: Clipping bounds. Symmetric, and applied per factor per cohort.
WINSOR_LOW = 0.01
WINSOR_HIGH = 0.99

#: Factors a block needs before it reports a score. Two is the smallest number
#: that is an agreement rather than an assertion.
MIN_FACTORS_PER_BLOCK = 2

#: A cohort whose factor has no spread cannot produce z-scores; everyone is at
#: the mean, and dividing by a near-zero deviation manufactures huge scores from
#: rounding. Below this the factor is skipped for that cohort.
MIN_STDEV = 1e-9


def percentile(values: Sequence[float], fraction: float) -> float:
    """Nearest-rank percentile on a sorted copy.

    Deliberately not an interpolating percentile: the value returned is one a
    company actually reported, which keeps a clipped series inside the range the
    market really traded at.
    """
    if not values:
        raise ValueError("percentile of an empty sequence")
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    index = int(round(fraction * (len(ordered) - 1)))
    return ordered[max(0, min(index, len(ordered) - 1))]


#: Below this a cohort has no tail to trim: removing one of five observations
#: from each end reshapes the distribution rather than tidying it.
MIN_TRIMMABLE = 5


def winsorise(values: Sequence[float], *, low: float = WINSOR_LOW, high: float = WINSOR_HIGH) -> list[float]:
    """Clip the tails, trimming at least one observation from each end.

    The percentile decides the clip in a large cohort; the one-observation floor
    decides it in a small one. See the module docstring for why the percentile
    alone is not enough.
    """
    if not values:
        return []
    ordered = sorted(values)
    count = len(ordered)
    if count < MIN_TRIMMABLE:
        return list(values)
    low_index = max(1, int(round(low * (count - 1))))
    high_index = min(count - 2, int(round(high * (count - 1))))
    if high_index < low_index:
        return list(values)
    floor = ordered[low_index]
    ceiling = ordered[high_index]
    return [min(max(value, floor), ceiling) for value in values]


def z_scores(values: dict[str, float]) -> dict[str, float]:
    """Standardise a cohort's values for one factor.

    Returns an empty mapping when the cohort has no spread — everyone at the
    mean is not everyone being average by a measurable amount, and dividing by a
    near-zero deviation turns rounding into conviction.
    """
    if len(values) < 2:
        return {}
    keys = list(values)
    clipped = winsorise([values[key] for key in keys])
    mean = sum(clipped) / len(clipped)
    variance = sum((value - mean) ** 2 for value in clipped) / (len(clipped) - 1)
    stdev = math.sqrt(variance)
    if stdev < MIN_STDEV:
        return {}
    return {key: (value - mean) / stdev for key, value in zip(keys, clipped, strict=True)}


def block_score(factor_z: dict[str, float | None], *, min_factors: int = MIN_FACTORS_PER_BLOCK) -> float | None:
    """Average the z-scores present in a block, if enough of them are present.

    ``None`` when fewer than ``min_factors`` survive. Zeroing a missing factor
    instead would assert the company is exactly average on something nobody
    measured, and in a four-factor block one such assertion moves the block score
    by a quarter of a standard deviation. Reporting a one-factor average is
    worse still: it hands back the fragile number wearing the composite's
    confidence.
    """
    present = [value for value in factor_z.values() if value is not None]
    if len(present) < min_factors:
        return None
    return sum(present) / len(present)


def composite(block_scores: dict[str, float | None], weights: dict[str, float]) -> float | None:
    """Weighted average over the blocks that have a score.

    Weights are renormalised across the blocks present, so a company missing its
    momentum block is not penalised by 15% of a standard deviation — it is scored
    on what is known about it. ``None`` when nothing is known.
    """
    usable = {name: score for name, score in block_scores.items() if score is not None and name in weights}
    if not usable:
        return None
    total_weight = sum(weights[name] for name in usable)
    if total_weight <= 0:
        return None
    return sum(weights[name] * score for name, score in usable.items()) / total_weight


def rank(scores: dict[str, float | None]) -> dict[str, int]:
    """Dense rank, best first. Companies with no composite are not ranked."""
    scored = [(symbol, score) for symbol, score in scores.items() if score is not None]
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return {symbol: position for position, (symbol, _score) in enumerate(scored, start=1)}

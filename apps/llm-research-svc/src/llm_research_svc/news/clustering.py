"""Multi-source event clustering by normalized title similarity.

The canonical-URL dedup key collapses the *same page*; this collapses the
*same story* published at different URLs (Finviz-indexed article vs the
publisher's own RSS entry, or two outlets wiring the same event). Pure
lexical matching — token Jaccard over stopword-filtered title tokens — is
deliberately chosen over embeddings: deterministic, dependency-free, cheap,
and unit-testable. Threshold errs conservative (false split ≫ false merge:
a wrong merge hides an article; a wrong split just shows two rows).
"""

from __future__ import annotations

import re

# Common headline words that carry no story identity.
_STOPWORDS = frozenset(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "with",
        "as",
        "by",
        "from",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "this",
        "that",
        "it",
        "its",
        "his",
        "her",
        "their",
        "new",
        "says",
        "said",
        "say",
        "after",
        "before",
        "over",
        "under",
        "amid",
        "will",
        "would",
        "could",
        "may",
        "might",
        "us",
    ]
)

_TOKEN_RE = re.compile(r"[a-z0-9$]+")

SIMILARITY_THRESHOLD = 0.55


def title_tokens(title: str) -> frozenset[str]:
    """Lowercased, stopword-filtered token set for similarity comparison."""
    return frozenset(t for t in _TOKEN_RE.findall(title.lower()) if t not in _STOPWORDS and len(t) > 1)


def title_similarity(a: frozenset[str], b: frozenset[str]) -> float:
    """Jaccard similarity of two token sets (0 when either is empty)."""
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def find_cluster(
    title: str,
    candidates: list[tuple[str, str]],
    *,
    threshold: float = SIMILARITY_THRESHOLD,
) -> str | None:
    """Best-matching cluster for ``title`` among (cluster_id, title) candidates.

    Returns the cluster_id of the highest-similarity candidate at/above the
    threshold, or None when the story is novel.
    """
    tokens = title_tokens(title)
    best_id: str | None = None
    best_score = threshold
    for cluster_id, candidate_title in candidates:
        score = title_similarity(tokens, title_tokens(candidate_title))
        if score >= best_score:
            best_id, best_score = cluster_id, score
    return best_id

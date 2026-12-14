"""rag-golden check: a golden set is valid against its snapshot and its progress is visible."""

from __future__ import annotations

import pytest
from platform_rag.golden import GoldenQuestion, GoldenSet
from platform_rag.golden_check import find_problems, summarize

pytestmark = pytest.mark.unit


def _q(qid: str, **overrides: object) -> GoldenQuestion:
    fields: dict[str, object] = {
        "id": qid,
        "question": "Why?",
        "lang": "en",
        "slice": "concept",
        "gold": frozenset({"a.md#x"}),
        "author": "owner",
        "reviewed": True,
        "origin": "human",
    }
    fields.update(overrides)
    return GoldenQuestion(**fields)  # type: ignore[arg-type]


def test_a_clean_set_has_no_problems() -> None:
    golden = GoldenSet("abc", (_q("q1"), _q("q2", lang="tr", pair="q1")))

    assert find_problems(golden, {"a.md#x"}) == []


def test_reports_labels_missing_from_the_snapshot() -> None:
    golden = GoldenSet("abc", (_q("q1", gold=frozenset({"gone.md#x"})),))

    assert find_problems(golden, {"a.md#x"}) == ["q1: gold not in snapshot abc: gone.md#x"]


def test_reports_a_pair_that_does_not_exist_or_shares_the_language() -> None:
    golden = GoldenSet("abc", (_q("q1"), _q("q2", pair="q9"), _q("q3", pair="q1")))

    assert find_problems(golden, {"a.md#x"}) == [
        "q2: pair q9 does not exist",
        "q3: pair q1 has the same language (en)",
    ]


def test_summary_counts_by_origin_and_shows_progress_to_the_targets() -> None:
    golden = GoldenSet(
        "abc",
        (
            _q("h1"),
            _q("q1", origin="llm", author="claude", reviewed=False),
            _q("q2", origin="llm", author="claude", reviewed=False, kind="unanswerable", gold=frozenset()),
        ),
    )

    text = summarize(golden)

    assert "3 / 300 questions" in text
    assert "human 1 / 100" in text
    assert "| llm | 1 | 0 | 1 |" in text  # answerable, multi-hop, unanswerable
    assert "unreviewed: 2" in text
    assert "without a reference answer: 3" in text

"""The retrieval gate fails a build whose retrieval is reliably worse than the stored baseline."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from platform_rag.ablation import QuestionResult
from platform_rag.gate import BaselineMismatchError, compare, load_baseline, render_gate, save_baseline

pytestmark = pytest.mark.unit

IDS = [f"q{i}" for i in range(20)]


def _results(recall: list[float]) -> dict[str, list[QuestionResult]]:
    return {
        "lexical+ctx": [
            QuestionResult(qid, {"recall@10": r, "mrr@10": r / 2, "ndcg@10": r})
            for qid, r in zip(IDS, recall, strict=True)
        ]
    }


BASE = _results([1.0] * 15 + [0.0] * 5)


def _roundtrip(tmp_path: Path) -> object:
    path = tmp_path / "baseline.json"
    save_baseline(path, BASE, snapshot="abc")
    return load_baseline(path)


def test_identical_results_pass(tmp_path: Path) -> None:
    verdicts = compare(_roundtrip(tmp_path), BASE, snapshot="abc")  # type: ignore[arg-type]

    assert not any(v.regressed for v in verdicts)
    assert {v.metric for v in verdicts} == {"recall@10", "mrr@10", "ndcg@10"}


def test_one_worse_question_is_listed_but_does_not_fail(tmp_path: Path) -> None:
    current = _results([0.0] + [1.0] * 14 + [0.0] * 5)

    verdicts = compare(_roundtrip(tmp_path), current, snapshot="abc")  # type: ignore[arg-type]
    recall = next(v for v in verdicts if v.metric == "recall@10")

    assert not recall.regressed
    assert recall.worse == ("q0",)


def test_a_broad_drop_fails(tmp_path: Path) -> None:
    current = _results([0.0] * 10 + [1.0] * 5 + [0.0] * 5)

    verdicts = compare(_roundtrip(tmp_path), current, snapshot="abc")  # type: ignore[arg-type]

    assert next(v for v in verdicts if v.metric == "recall@10").regressed
    assert "REGRESSED" in render_gate(verdicts)


def test_an_improvement_passes(tmp_path: Path) -> None:
    current = _results([1.0] * 20)

    verdicts = compare(_roundtrip(tmp_path), current, snapshot="abc")  # type: ignore[arg-type]

    assert not any(v.regressed for v in verdicts)


def test_a_changed_golden_set_or_snapshot_needs_a_new_baseline(tmp_path: Path) -> None:
    baseline = _roundtrip(tmp_path)
    fewer = {"lexical+ctx": BASE["lexical+ctx"][:-1]}

    with pytest.raises(BaselineMismatchError, match="--record"):
        compare(baseline, fewer, snapshot="abc")  # type: ignore[arg-type]
    with pytest.raises(BaselineMismatchError, match="snapshot"):
        compare(baseline, BASE, snapshot="def")  # type: ignore[arg-type]


def test_the_baseline_file_is_stable_json(tmp_path: Path) -> None:
    path = tmp_path / "baseline.json"
    save_baseline(path, BASE, snapshot="abc")
    first = path.read_text()
    save_baseline(path, BASE, snapshot="abc")

    assert path.read_text() == first
    assert json.loads(first)["snapshot"] == "abc"

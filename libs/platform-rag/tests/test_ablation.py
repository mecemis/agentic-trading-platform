"""The ablation runs every arm over the same questions and reports metrics with intervals."""

from __future__ import annotations

import pytest
from platform_rag.ablation import default_arms, embedding_arms, lexical_arms, render_report, run_ablation
from platform_rag.documents import Document, SourceKind
from platform_rag.golden import GoldenQuestion, GoldenSet
from platform_rag.snapshot import Corpus
from rag_fakes import BagOfWordsEmbedder

pytestmark = pytest.mark.unit


def _doc(doc_id: str, text: str) -> Document:
    return Document(doc_id, SourceKind.DOCSTRING, doc_id.split("::")[0], doc_id, text, 1, 2, "")


CORPUS = Corpus(
    snapshot="abc123",
    committed_at="2026-12-14T00:00:00+00:00",
    documents=(
        _doc("risk.py::kill", "kill switch halts every order"),
        _doc("bus.py::outbox", "outbox event dispatcher"),
        _doc("risk.py::limits", "risk limits per symbol"),
    ),
)


def _q(qid: str, text: str, gold: str, lang: str = "en", slice_: str = "concept") -> GoldenQuestion:
    return GoldenQuestion(qid, text, lang, slice_, frozenset({gold}), "claude", False)


GOLDEN = GoldenSet(
    snapshot="abc123",
    questions=(
        _q("q1", "emergency stop", "risk.py::kill"),
        _q("q2", "outbox dispatcher", "bus.py::outbox", slice_="identifier"),
        _q("q3", "risk limits", "risk.py::limits", lang="tr"),
    ),
)


def test_every_arm_scores_every_question() -> None:
    results = run_ablation(CORPUS, GOLDEN, default_arms(BagOfWordsEmbedder()))

    assert set(results) == {arm.name for arm in default_arms(BagOfWordsEmbedder())}
    for per_question in results.values():
        assert [r.question_id for r in per_question] == ["q1", "q2", "q3"]
        assert set(per_question[0].scores) == {"recall@5", "recall@10", "mrr@10", "ndcg@10", "hit@5", "chars@10"}


def test_dense_arms_find_the_paraphrase_that_lexical_misses() -> None:
    results = run_ablation(CORPUS, GOLDEN, default_arms(BagOfWordsEmbedder()))

    assert results["lexical"][0].scores["hit@5"] == 0.0
    assert results["dense"][0].scores["hit@5"] == 1.0


def test_report_names_the_snapshot_slices_and_paired_differences() -> None:
    arms = default_arms(BagOfWordsEmbedder())
    results = run_ablation(CORPUS, GOLDEN, arms)

    report = render_report(results, GOLDEN, CORPUS, embedder_name="fake-bow", baselines=["lexical"])

    assert "abc123" in report
    assert "| hybrid+ctx |" in report
    assert "## Recall@10 by slice" in report
    assert "| tr |" in report
    assert "vs lexical" in report
    assert "n=3" in report


def test_context_size_is_reported_so_bigger_chunks_cannot_hide_behind_recall() -> None:
    results = run_ablation(CORPUS, GOLDEN, default_arms(BagOfWordsEmbedder()))

    outbox = results["lexical"][1]
    assert outbox.scores["chars@10"] == len("outbox event dispatcher")
    report = render_report(results, GOLDEN, CORPUS, embedder_name="fake-bow", baselines=["lexical"])
    assert "chars@10" in report


def test_several_models_share_the_lexical_arms_and_get_prefixed_embedding_arms() -> None:
    other = BagOfWordsEmbedder()
    other.name = "other"
    arms = lexical_arms() + embedding_arms(BagOfWordsEmbedder(), prefix="bow:") + embedding_arms(other, prefix="other:")

    names = [arm.name for arm in arms]

    assert names.count("lexical") == 1
    assert {"bow:dense+ctx", "other:dense+ctx", "other:fixed:hybrid"} <= set(names)
    assert len(names) == len(set(names))


def test_report_has_one_paired_section_per_baseline() -> None:
    results = run_ablation(CORPUS, GOLDEN, default_arms(BagOfWordsEmbedder()))

    report = render_report(results, GOLDEN, CORPUS, embedder_name="fake-bow", baselines=["lexical", "dense+ctx"])

    assert "## Paired differences vs lexical" in report
    assert "## Paired differences vs dense+ctx" in report


def test_unanswerable_questions_are_not_scored_for_retrieval() -> None:
    unanswerable = GoldenQuestion(
        "u1", "the moon base", "en", "concept", frozenset(), "claude", False, kind="unanswerable"
    )
    golden = GoldenSet("abc123", (*GOLDEN.questions, unanswerable))

    results = run_ablation(CORPUS, golden, lexical_arms())
    report = render_report(results, golden, CORPUS, embedder_name="none", baselines=["lexical"])

    assert [r.question_id for r in results["lexical"]] == ["q1", "q2", "q3"]
    assert "n=3 retrievable (1 unanswerable not scored)" in report


def test_human_and_llm_written_questions_are_reported_separately() -> None:
    human = GoldenQuestion(
        "h1", "kill switch", "en", "concept", frozenset({"risk.py::kill"}), "owner", True, origin="human"
    )
    golden = GoldenSet("abc123", (*GOLDEN.questions, human))

    report = render_report(
        run_ablation(CORPUS, golden, lexical_arms()), golden, CORPUS, embedder_name="none", baselines=["lexical"]
    )

    assert "| human | 1 |" in report
    assert "| llm | 3 |" in report

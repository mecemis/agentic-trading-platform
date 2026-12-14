"""Golden set: loading, validation, and the seed set's labels against its pinned snapshot."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from platform_rag.golden import load_golden, unknown_gold
from platform_rag.snapshot import build_corpus

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[3]
GOLDEN_FILES = sorted((REPO / "evals/retrieval").glob("golden-*.json"))


def _write(
    tmp_path: Path, questions: list[dict[str, object]], name: str = "golden.json", snapshot: str = "abc"
) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps({"snapshot": snapshot, "questions": questions}))
    return path


def _question(qid: str = "q1", **overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": qid,
        "question": "Why NATS?",
        "lang": "en",
        "slice": "concept",
        "gold": ["docs/adr/001.md#context"],
        "type": "answerable",
        "origin": "human",
        "author": "owner",
        "reviewed": True,
    }
    return {**base, **overrides}


def test_loads_questions_with_their_slices(tmp_path: Path) -> None:
    golden = load_golden(_write(tmp_path, [_question(pair="q9")]))

    assert golden.snapshot == "abc"
    question = golden.questions[0]
    assert (question.lang, question.slice, question.pair) == ("en", "concept", "q9")
    assert question.gold == frozenset({"docs/adr/001.md#context"})


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"gold": []}, "gold"),
        ({"lang": "de"}, "lang"),
        ({"slice": "vibes"}, "slice"),
        ({"type": "trivia"}, "type"),
        ({"origin": "crowd"}, "origin"),
        ({"type": "multi-hop"}, "at least two"),
        ({"type": "unanswerable"}, "unanswerable"),
        ({"reference": ""}, "reference"),
    ],
)
def test_rejects_invalid_questions(tmp_path: Path, overrides: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        load_golden(_write(tmp_path, [_question(**overrides)]))


def test_loads_type_origin_and_reference(tmp_path: Path) -> None:
    golden = load_golden(
        _write(
            tmp_path,
            [
                _question("q1", reference="Because of JetStream."),
                _question("q2", type="unanswerable", gold=[], origin="llm", author="claude"),
                _question("q3", type="multi-hop", gold=["a", "b"]),
            ],
        )
    )

    q1, q2, q3 = golden.questions
    assert (q1.kind, q1.origin, q1.reference) == ("answerable", "human", "Because of JetStream.")
    assert (q2.kind, q2.origin, q2.gold, q2.reference) == ("unanswerable", "llm", frozenset(), None)
    assert q3.kind == "multi-hop"


def test_retrievable_questions_are_the_ones_with_gold_documents(tmp_path: Path) -> None:
    golden = load_golden(_write(tmp_path, [_question("q1"), _question("q2", type="unanswerable", gold=[])]))

    assert [q.id for q in golden.retrievable] == ["q1"]


def test_merges_several_files_pinned_to_the_same_snapshot(tmp_path: Path) -> None:
    first = _write(tmp_path, [_question("q1")], name="a.json")
    second = _write(tmp_path, [_question("h1")], name="b.json")

    golden = load_golden(first, second)

    assert golden.snapshot == "abc"
    assert [q.id for q in golden.questions] == ["q1", "h1"]


def test_rejects_files_pinned_to_different_snapshots(tmp_path: Path) -> None:
    first = _write(tmp_path, [_question("q1")], name="a.json")
    second = _write(tmp_path, [_question("h1")], name="b.json", snapshot="def")

    with pytest.raises(ValueError, match="snapshot"):
        load_golden(first, second)


def test_rejects_duplicate_ids_across_files(tmp_path: Path) -> None:
    first = _write(tmp_path, [_question("q1")], name="a.json")
    second = _write(tmp_path, [_question("q1")], name="b.json")

    with pytest.raises(ValueError, match="duplicate"):
        load_golden(first, second)


def test_an_empty_file_is_a_valid_start(tmp_path: Path) -> None:
    golden = load_golden(_write(tmp_path, []))

    assert golden.questions == ()


def test_rejects_duplicate_ids(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="duplicate"):
        load_golden(_write(tmp_path, [_question(), _question()]))


def test_unknown_gold_lists_labels_missing_from_the_corpus(tmp_path: Path) -> None:
    golden = load_golden(_write(tmp_path, [_question(gold=["a", "b"])]))

    assert unknown_gold(golden, {"a"}) == {"q1": {"b"}}


def test_every_committed_label_exists_at_the_pinned_snapshot() -> None:
    golden = load_golden(*GOLDEN_FILES)
    corpus = build_corpus(REPO, rev=golden.snapshot)

    assert unknown_gold(golden, {d.doc_id for d in corpus.documents}) == {}
    pairs = {q.pair for q in golden.questions if q.pair}
    assert pairs <= {q.id for q in golden.questions}

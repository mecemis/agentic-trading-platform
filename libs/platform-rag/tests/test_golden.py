"""Golden set: loading, validation, and the seed set's labels against its pinned snapshot."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from platform_rag.golden import load_golden, unknown_gold
from platform_rag.snapshot import build_corpus

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[3]
SEED = REPO / "evals/retrieval/golden-seed.json"


def _write(tmp_path: Path, questions: list[dict[str, object]]) -> Path:
    path = tmp_path / "golden.json"
    path.write_text(json.dumps({"snapshot": "abc", "questions": questions}))
    return path


def _question(qid: str = "q1", **overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": qid,
        "question": "Why NATS?",
        "lang": "en",
        "slice": "concept",
        "gold": ["docs/adr/001.md#context"],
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
    ],
)
def test_rejects_invalid_questions(tmp_path: Path, overrides: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        load_golden(_write(tmp_path, [_question(**overrides)]))


def test_rejects_duplicate_ids(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="duplicate"):
        load_golden(_write(tmp_path, [_question(), _question()]))


def test_unknown_gold_lists_labels_missing_from_the_corpus(tmp_path: Path) -> None:
    golden = load_golden(_write(tmp_path, [_question(gold=["a", "b"])]))

    assert unknown_gold(golden, {"a"}) == {"q1": {"b"}}


def test_every_seed_label_exists_at_the_pinned_snapshot() -> None:
    golden = load_golden(SEED)
    corpus = build_corpus(REPO, rev=golden.snapshot)

    assert unknown_gold(golden, {d.doc_id for d in corpus.documents}) == {}
    pairs = {q.pair for q in golden.questions if q.pair}
    assert pairs <= {q.id for q in golden.questions}

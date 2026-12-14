"""LLM-drafted golden questions: sampling, drafting with a model, and the filters that reject bad drafts."""

from __future__ import annotations

import pytest
from platform_llm.base import MockLLMClient
from platform_rag.documents import Document, SourceKind
from platform_rag.drafting import (
    Candidate,
    draft_multi_hop,
    draft_question,
    draft_unanswerable,
    echo_length,
    multi_hop_pairs,
    reject_reason,
    sample_documents,
    to_golden_entries,
)

pytestmark = pytest.mark.unit

LONG = "The outbox row is written in the same transaction as the business row, so no event is lost. " * 3


def _doc(doc_id: str, kind: SourceKind, text: str = LONG, title: str = "") -> Document:
    path = doc_id.split("::")[0].split("#")[0]
    return Document(doc_id, kind, path, title or doc_id, text, 1, 5)


DOCS = [
    *[_doc(f"a{i}.py::f", SourceKind.DOCSTRING) for i in range(10)],
    *[_doc(f"d{i}.md#s", SourceKind.MARKDOWN) for i in range(10)],
    *[_doc(f"commit:{i:012d}", SourceKind.COMMIT) for i in range(10)],
    _doc("tiny.py::g", SourceKind.DOCSTRING, text="Short."),
]


def test_sampling_follows_the_quotas_and_skips_short_and_excluded_documents() -> None:
    picked = sample_documents(DOCS, {SourceKind.DOCSTRING: 3, SourceKind.MARKDOWN: 2}, seed=1, exclude={"a0.py::f"})

    kinds = [d.kind for d in picked]
    assert kinds.count(SourceKind.DOCSTRING) == 3
    assert kinds.count(SourceKind.MARKDOWN) == 2
    assert "a0.py::f" not in {d.doc_id for d in picked}
    assert "tiny.py::g" not in {d.doc_id for d in picked}


def test_sampling_is_deterministic_for_a_seed() -> None:
    quotas = {SourceKind.DOCSTRING: 4}

    assert sample_documents(DOCS, quotas, seed=7) == sample_documents(DOCS, quotas, seed=7)


def test_multi_hop_pairs_link_a_section_to_the_code_unit_it_names() -> None:
    section = _doc(
        "docs/events.md#outbox", SourceKind.MARKDOWN, text=LONG + " See `OutboxDispatcher` for the drain loop."
    )
    unit = _doc(
        "libs/ev/outbox.py::OutboxDispatcher",
        SourceKind.DOCSTRING,
        title="OutboxDispatcher",
        text=LONG + " Drains rows.",
    )
    unrelated = _doc("libs/ev/bus.py::Bus", SourceKind.DOCSTRING, title="Bus")

    assert multi_hop_pairs([section, unit, unrelated], n=5, seed=0) == [(section, unit)]


def test_echo_length_is_the_longest_shared_run_of_words() -> None:
    assert echo_length("Is the outbox row written in the same transaction?", LONG) == 5
    assert echo_length("How are events kept?", LONG) == 0


@pytest.mark.parametrize(
    ("question", "usable", "existing", "reason"),
    [
        ("According to the passage, why is no event lost?", True, [], "refers to the source"),
        ("Bu metne göre olay neden kaybolmaz?", True, [], "refers to the source"),
        ("Is the outbox row written in the same transaction as the business row?", True, [], "echo"),
        ("Why can an event not be lost after a crash?", False, [], "not usable"),
        (
            "Why can an event not get lost after a crash?",
            True,
            ["Why can an event not be lost after a crash?"],
            "duplicate",
        ),
        ("Why is no event lost, and how is the row drained?", True, [], "compound"),
        ("Olay neden kaybolmaz ve satır nasıl boşaltılır?", True, [], "compound"),
        ("Why can an event not be lost after a crash?", True, [], None),
        ("How do kill switch and drawdown limits interact?", True, [], None),
        ("Kill switch ve drawdown limitleri nasıl etkileşir?", True, [], None),
    ],
)
def test_filters_reject_echoes_duplicates_and_source_references(
    question: str, usable: bool, existing: list[str], reason: str | None
) -> None:
    candidate = Candidate(question, "Because ...", "en", "concept", "answerable", ("a.py::f",), "m", usable)

    result = reject_reason(candidate, LONG, existing)

    assert (result is None) if reason is None else (reason in (result or ""))


async def test_a_single_document_draft_is_labelled_with_that_document() -> None:
    client = MockLLMClient(
        responses=[
            {"usable": True, "question": "Neden olay kaybolmaz?", "reference": "Aynı işlem.", "slice": "concept"}
        ]
    )
    doc = DOCS[0]

    candidate = await draft_question(client, "qwen2.5:14b", doc, lang="tr")

    assert candidate == Candidate(
        "Neden olay kaybolmaz?", "Aynı işlem.", "tr", "concept", "answerable", (doc.doc_id,), "qwen2.5:14b", True
    )
    call = client.calls[0]
    assert "<passage" in call["user"] and doc.text in call["user"]
    assert "Turkish" in call["system"]


async def test_a_multi_hop_draft_needs_both_documents() -> None:
    client = MockLLMClient(responses=[{"usable": True, "question": "Q?", "reference": "R.", "slice": "identifier"}])
    first, second = DOCS[0], DOCS[10]

    candidate = await draft_multi_hop(client, "m", first, second, lang="en")

    assert (candidate.kind, candidate.gold) == ("multi-hop", (first.doc_id, second.doc_id))
    assert first.text in client.calls[0]["user"] and second.text in client.calls[0]["user"]


async def test_an_unanswerable_draft_has_no_gold_and_names_the_real_components() -> None:
    client = MockLLMClient(
        responses=[
            {"usable": True, "question": "How does the options desk hedge?", "reference": "", "slice": "concept"}
        ]
    )

    candidate = await draft_unanswerable(client, "m", ["risk-engine-svc", "api-gateway"], lang="en")

    assert (candidate.kind, candidate.gold, candidate.reference) == ("unanswerable", (), None)
    assert "risk-engine-svc" in client.calls[0]["user"]


def test_golden_entries_are_numbered_and_marked_unreviewed_llm_drafts() -> None:
    candidates = [
        Candidate("Q1?", "R1.", "en", "concept", "answerable", ("a.py::f",), "m", True),
        Candidate("Q2?", "", "tr", "concept", "unanswerable", (), "m", True),
    ]

    entries = to_golden_entries(candidates, start=5)

    assert [e["id"] for e in entries] == ["d005", "d006"]
    assert entries[0] == {
        "id": "d005",
        "question": "Q1?",
        "lang": "en",
        "type": "answerable",
        "slice": "concept",
        "gold": ["a.py::f"],
        "reference": "R1.",
        "origin": "llm",
        "author": "m",
        "reviewed": False,
    }
    assert "reference" not in entries[1]


def test_multi_hop_pairs_skip_sections_already_labelled() -> None:
    section = _doc("docs/events.md#outbox", SourceKind.MARKDOWN, text=LONG + " See `OutboxDispatcher`.")
    unit = _doc("libs/ev/outbox.py::OutboxDispatcher", SourceKind.DOCSTRING, title="OutboxDispatcher")

    assert multi_hop_pairs([section, unit], n=5, seed=0, exclude={"docs/events.md#outbox"}) == []

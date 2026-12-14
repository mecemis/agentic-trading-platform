"""The drafting run: plan, draft, filter, and keep the rejected drafts with their reasons."""

from __future__ import annotations

import pytest
from platform_llm.base import MockLLMClient
from platform_rag.documents import Document, SourceKind
from platform_rag.draft_cli import DraftPlan, refilter, run_drafts

pytestmark = pytest.mark.unit

TEXT = "The risk engine rejects new exposure while the kill switch is engaged, but closing orders pass. " * 3


def _docs() -> list[Document]:
    return [Document(f"a{i}.py::f", SourceKind.DOCSTRING, f"a{i}.py", "f", TEXT, 1, 2) for i in range(4)]


def _reply(question: str, usable: bool = True) -> dict[str, object]:
    return {"usable": usable, "question": question, "reference": "Closes pass.", "slice": "concept"}


async def test_accepted_and_rejected_drafts_are_kept_apart_with_reasons() -> None:
    client = MockLLMClient(
        responses=[
            _reply("Can I still close a position during an emergency stop?"),
            _reply("Can I still close a position during an emergency halt?"),  # near duplicate
            _reply("What?", usable=False),
            _reply("Does the risk engine reject new exposure while the kill switch is engaged?"),  # echo
        ]
    )
    plan = DraftPlan(quotas={SourceKind.DOCSTRING: 4}, multi_hop=0, unanswerable=0, tr_share=0.0, seed=0)

    accepted, rejected = await run_drafts(client, "m", _docs(), plan, components=[], existing=[])

    assert [c.question for c in accepted] == ["Can I still close a position during an emergency stop?"]
    reasons = [r["reason"] for r in rejected]
    assert reasons[0].startswith("duplicate")
    assert reasons[1] == "not usable"
    assert reasons[2].startswith("echo")


async def test_the_turkish_share_is_drafted_in_turkish() -> None:
    client = MockLLMClient(responses=[_reply(f"Soru {i} neden önemli?") for i in range(4)])
    plan = DraftPlan(quotas={SourceKind.DOCSTRING: 4}, multi_hop=0, unanswerable=0, tr_share=1.0, seed=0)

    accepted, _ = await run_drafts(client, "m", _docs(), plan, components=[], existing=[])

    assert {c.lang for c in accepted} == {"tr"}


async def test_unanswerable_drafts_are_planned_too() -> None:
    client = MockLLMClient(responses=[_reply("Does the platform trade options on Deribit?")])
    plan = DraftPlan(quotas={}, multi_hop=0, unanswerable=1, tr_share=0.0, seed=0)

    accepted, _ = await run_drafts(client, "m", _docs(), plan, components=["risk-engine-svc"], existing=[])

    assert [(c.kind, c.gold) for c in accepted] == [("unanswerable", ())]


def test_refilter_applies_todays_filters_to_an_earlier_run() -> None:
    entries = [
        {"id": "d001", "question": "Why is no event lost, and how is the row drained?", "gold": ["a"]},
        {"id": "d002", "question": "Why can an event not be lost after a crash?", "gold": ["b"]},
        {"id": "d003", "question": "Why can an event not get lost after a crash?", "gold": ["c"]},
    ]

    kept, rejected = refilter(entries, existing=[])

    assert [e["id"] for e in kept] == ["d002"]
    assert [r["reason"].split(":")[0] for r in rejected] == ["compound question", "duplicate of"]

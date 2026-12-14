"""The golden question set: questions, their slices and the documents that answer them.

Labels are document ids, pinned to the snapshot the set was written against, so
a chunking change never invalidates them and a re-pin is a deliberate act.
"""

from __future__ import annotations

import json
from collections.abc import Set
from dataclasses import dataclass
from pathlib import Path

LANGS = frozenset({"en", "tr"})
SLICES = frozenset({"concept", "identifier"})


@dataclass(frozen=True, slots=True)
class GoldenQuestion:
    id: str
    question: str
    lang: str
    slice: str
    gold: frozenset[str]
    author: str
    reviewed: bool
    pair: str | None = None


@dataclass(frozen=True, slots=True)
class GoldenSet:
    snapshot: str
    questions: tuple[GoldenQuestion, ...]


def load_golden(path: Path) -> GoldenSet:
    raw = json.loads(path.read_text(encoding="utf-8"))
    questions = tuple(_question(item) for item in raw["questions"])
    ids = [q.id for q in questions]
    duplicates = sorted({qid for qid in ids if ids.count(qid) > 1})
    if duplicates:
        raise ValueError(f"duplicate question ids: {duplicates}")
    return GoldenSet(snapshot=str(raw["snapshot"]), questions=questions)


def _question(item: dict[str, object]) -> GoldenQuestion:
    qid = str(item["id"])
    gold = item["gold"]
    if not isinstance(gold, list) or not gold:
        raise ValueError(f"{qid}: gold must list at least one document id")
    if item["lang"] not in LANGS:
        raise ValueError(f"{qid}: lang must be one of {sorted(LANGS)}")
    if item["slice"] not in SLICES:
        raise ValueError(f"{qid}: slice must be one of {sorted(SLICES)}")
    pair = item.get("pair")
    return GoldenQuestion(
        id=qid,
        question=str(item["question"]),
        lang=str(item["lang"]),
        slice=str(item["slice"]),
        gold=frozenset(str(doc_id) for doc_id in gold),
        author=str(item["author"]),
        reviewed=bool(item["reviewed"]),
        pair=str(pair) if pair else None,
    )


def unknown_gold(golden: GoldenSet, doc_ids: Set[str]) -> dict[str, set[str]]:
    """Labels that name no document in the corpus, by question id."""
    missing = {q.id: set(q.gold - doc_ids) for q in golden.questions}
    return {qid: ids for qid, ids in missing.items() if ids}

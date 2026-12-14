"""The golden question set: questions, their slices and the documents that answer them.

Labels are document ids, pinned to the snapshot the set was written against, so
a chunking change never invalidates them and a re-pin is a deliberate act.

A set can span several files (Claude's seed, LLM-drafted questions, the owner's
hand-written ones). They must name the same snapshot, and ids are unique
across all of them, so per-origin results can be reported side by side.
"""

from __future__ import annotations

import json
from collections.abc import Set
from dataclasses import dataclass
from pathlib import Path

LANGS = frozenset({"en", "tr"})
SLICES = frozenset({"concept", "identifier"})
KINDS = frozenset({"answerable", "multi-hop", "unanswerable"})
ORIGINS = frozenset({"human", "llm"})
MULTI_HOP_MIN_GOLD = 2
DEFAULT_GOLDEN_GLOB = "evals/retrieval/golden-*.json"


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
    kind: str = "answerable"
    origin: str = "llm"
    reference: str | None = None


@dataclass(frozen=True, slots=True)
class GoldenSet:
    snapshot: str
    questions: tuple[GoldenQuestion, ...]

    @property
    def retrievable(self) -> tuple[GoldenQuestion, ...]:
        """Questions with gold documents; unanswerable ones have nothing to retrieve."""
        return tuple(q for q in self.questions if q.gold)


def load_golden(*paths: Path) -> GoldenSet:
    if not paths:
        raise ValueError("no golden files given")
    snapshots: dict[str, Path] = {}
    questions: list[GoldenQuestion] = []
    for path in paths:
        raw = json.loads(path.read_text(encoding="utf-8"))
        snapshots.setdefault(str(raw["snapshot"]), path)
        questions.extend(_question(item) for item in raw["questions"])
    if len(snapshots) > 1:
        pins = ", ".join(f"{path.name}={sha[:12]}" for sha, path in snapshots.items())
        raise ValueError(f"golden files are pinned to different snapshots: {pins}")
    ids = [q.id for q in questions]
    duplicates = sorted({qid for qid in ids if ids.count(qid) > 1})
    if duplicates:
        raise ValueError(f"duplicate question ids: {duplicates}")
    return GoldenSet(snapshot=next(iter(snapshots)), questions=tuple(questions))


def _question(item: dict[str, object]) -> GoldenQuestion:
    qid = str(item["id"])
    kind = str(item["type"])
    _check(qid, "lang", item["lang"], LANGS)
    _check(qid, "slice", item["slice"], SLICES)
    _check(qid, "type", kind, KINDS)
    _check(qid, "origin", item["origin"], ORIGINS)
    gold = item["gold"]
    if not isinstance(gold, list):
        raise ValueError(f"{qid}: gold must be a list of document ids")
    _check_gold(qid, kind, len(gold))
    reference = item.get("reference")
    if reference is not None and not str(reference).strip():
        raise ValueError(f"{qid}: reference must be omitted or non-empty")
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
        kind=kind,
        origin=str(item["origin"]),
        reference=str(reference) if reference is not None else None,
    )


def _check(qid: str, field: str, value: object, allowed: frozenset[str]) -> None:
    if value not in allowed:
        raise ValueError(f"{qid}: {field} must be one of {sorted(allowed)}, got {value!r}")


def _check_gold(qid: str, kind: str, count: int) -> None:
    if kind == "unanswerable" and count:
        raise ValueError(f"{qid}: an unanswerable question has no gold documents")
    if kind == "answerable" and not count:
        raise ValueError(f"{qid}: gold must list at least one document id")
    if kind == "multi-hop" and count < MULTI_HOP_MIN_GOLD:
        raise ValueError(f"{qid}: a multi-hop question needs at least two gold documents")


def unknown_gold(golden: GoldenSet, doc_ids: Set[str]) -> dict[str, set[str]]:
    """Labels that name no document in the corpus, by question id."""
    missing = {q.id: set(q.gold - doc_ids) for q in golden.questions}
    return {qid: ids for qid, ids in missing.items() if ids}

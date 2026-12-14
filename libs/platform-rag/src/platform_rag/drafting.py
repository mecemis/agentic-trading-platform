"""Draft golden questions with an LLM, then filter out the drafts that would flatter retrieval.

Three kinds of draft:

- **answerable**: one sampled document, one question it answers.
- **multi-hop**: a Markdown section paired with the code unit it names in
  backticks, and a question that needs both.
- **unanswerable**: a plausible question about something the platform does
  not have. The model only sees the list of real components, never the corpus,
  so a reviewer must confirm with ``rag-search`` that nothing answers it.

Drafts reuse the corpus wording, which makes retrieval look better than it is.
The filters reject the worst of it (long copied word runs, "according to the
passage"), and every result is still reported separately from hand-written
questions. Nothing here writes the golden set: drafts go to a review file.
"""

from __future__ import annotations

import hashlib
import random
import re
from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass
from typing import Any

from platform_llm.base import LLMClient

from platform_rag.documents import Document, SourceKind

MIN_DOC_CHARS = 200
MAX_PASSAGE_CHARS = 4000
ECHO_LIMIT = 6
DUPLICATE_JACCARD = 0.6
MAX_TOKENS = 600
_WORD = re.compile(r"\w+", re.UNICODE)
_BACKTICKED = re.compile(r"`([A-Za-z_][A-Za-z0-9_]{3,})`")
_SOURCE_REFERENCE = re.compile(
    r"\b(passage|the text|this text|the document|this document|this commit|the snippet|the excerpt)\b"
    r"|metne göre|bu metin|bu belge|pasaj",
    re.IGNORECASE,
)
_COMPOUND = re.compile(r",? and (what|how|why|where|which|when|who|does|do|is|are|can)\b|;|\?.+\?", re.IGNORECASE)
# Turkish puts the question word late, so "ve" plus two question words marks two questions.
_TR_QUESTION_WORDS = frozenset(
    {"neden", "niçin", "nasıl", "ne", "neyi", "hangi", "nerede", "kim", "mı", "mi", "mu", "mü"}
)
_LANGUAGE = {"en": "English", "tr": "Turkish"}

_RULES = """\
Rules:
- Ask as someone who has NOT read the source. Do not copy its phrases; paraphrase.
- Never mention "the passage", "the text", "this document" or similar.
- Ask ONE thing, in at most 25 words, the way a person types into a chat box.
  No compound questions joined by "and".
- Prefer why / how / what-happens-when questions over trivia.
- The reference answer is one to three sentences, grounded only in the source.
- slice is "identifier" if the question names a code identifier (function, class,
  env var, metric or subject name), otherwise "concept".
- Write the question and the reference answer in {language}.
- If the source is too thin for a useful question, set usable to false."""

SINGLE_SYSTEM = f"""\
You write evaluation questions for an assistant that answers questions about a
software platform from its own code, docs and commit history. You get one source
from the platform. Write ONE question that a developer or operator new to the
platform might ask and that this source fully answers.

{_RULES}"""

MULTI_HOP_SYSTEM = f"""\
You write evaluation questions for an assistant that answers questions about a
software platform from its own code, docs and commit history. You get two sources.
Write ONE question whose full answer needs BOTH sources: neither alone is enough.

{_RULES}"""

UNANSWERABLE_SYSTEM = """\
You write evaluation questions for an assistant that answers questions about a
crypto paper-trading platform. The assistant must refuse questions the platform's
docs cannot answer. Write ONE plausible question about a feature, component or
behaviour this platform does NOT have and whose docs would not mention, but that
a similar platform might (for example a specific integration, report, data source
or component not in the list). Do not ask whether it trades live or with real
money: its docs answer that (paper only). Ask ONE thing, in at most 25 words,
naturally, as if you assumed the feature exists. Leave reference empty.
Write the question in {language}. Set usable to true and slice to "concept"."""

DRAFT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "usable": {"type": "boolean"},
        "question": {"type": "string"},
        "reference": {"type": "string"},
        "slice": {"type": "string", "enum": ["concept", "identifier"]},
    },
    "required": ["usable", "question", "reference", "slice"],
}


@dataclass(frozen=True, slots=True)
class Candidate:
    question: str
    reference: str | None
    lang: str
    slice: str
    kind: str
    gold: tuple[str, ...]
    author: str
    usable: bool


def prompt_hash() -> str:
    """Identifies the drafting prompts: a changed prompt is a different drafter."""
    text = "\n".join((SINGLE_SYSTEM, MULTI_HOP_SYSTEM, UNANSWERABLE_SYSTEM))
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def sample_documents(
    docs: Sequence[Document],
    quotas: Mapping[SourceKind, int],
    *,
    seed: int,
    exclude: Set[str] = frozenset(),
) -> list[Document]:
    rng = random.Random(seed)
    picked: list[Document] = []
    for kind, count in quotas.items():
        pool = [d for d in docs if d.kind == kind and d.doc_id not in exclude and len(d.text) >= MIN_DOC_CHARS]
        picked.extend(rng.sample(pool, min(count, len(pool))))
    return picked


def multi_hop_pairs(
    docs: Sequence[Document], *, n: int, seed: int, exclude: Set[str] = frozenset()
) -> list[tuple[Document, Document]]:
    """Markdown sections paired with a code unit, in another file, that they name in backticks."""
    units: dict[str, list[Document]] = {}
    for doc in docs:
        if doc.kind == SourceKind.DOCSTRING and len(doc.text) >= MIN_DOC_CHARS // 2:
            units.setdefault(doc.title.rsplit(".", 1)[-1], []).append(doc)
    pairs: list[tuple[Document, Document]] = []
    for section in docs:
        if section.kind != SourceKind.MARKDOWN or len(section.text) < MIN_DOC_CHARS or section.doc_id in exclude:
            continue
        for name in dict.fromkeys(_BACKTICKED.findall(section.text)):
            pairs.extend((section, unit) for unit in units.get(name, []) if unit.path != section.path)
    rng = random.Random(seed)
    return rng.sample(pairs, min(n, len(pairs)))


def echo_length(question: str, passage: str) -> int:
    """The longest run of consecutive words the question shares with the passage."""
    q, p = _words(question), _words(passage)
    best = 0
    previous = [0] * (len(p) + 1)
    for qw in q:
        current = [0] * (len(p) + 1)
        for j, pw in enumerate(p, start=1):
            if qw == pw:
                current[j] = previous[j - 1] + 1
                best = max(best, current[j])
        previous = current
    return best


def reject_reason(candidate: Candidate, passage: str, existing: Sequence[str]) -> str | None:
    if not candidate.usable or not candidate.question.strip():
        return "not usable"
    if _SOURCE_REFERENCE.search(candidate.question):
        return "refers to the source"
    if _is_compound(candidate.question):
        return "compound question"
    echo = echo_length(candidate.question, passage)
    if echo >= ECHO_LIMIT:
        return f"echo of {echo} words"
    words = set(_words(candidate.question))
    for other in existing:
        theirs = set(_words(other))
        if words and len(words & theirs) / len(words | theirs) >= DUPLICATE_JACCARD:
            return f"duplicate of: {other}"
    return None


async def draft_question(client: LLMClient, model: str, doc: Document, *, lang: str) -> Candidate:
    data = await _call(client, model, SINGLE_SYSTEM.format(language=_LANGUAGE[lang]), _passage(doc))
    return _candidate(data, lang, "answerable", (doc.doc_id,), model)


async def draft_multi_hop(client: LLMClient, model: str, first: Document, second: Document, *, lang: str) -> Candidate:
    user = f"{_passage(first, 'source 1')}\n\n{_passage(second, 'source 2')}"
    data = await _call(client, model, MULTI_HOP_SYSTEM.format(language=_LANGUAGE[lang]), user)
    return _candidate(data, lang, "multi-hop", (first.doc_id, second.doc_id), model)


async def draft_unanswerable(client: LLMClient, model: str, components: Sequence[str], *, lang: str) -> Candidate:
    user = "The platform's components:\n" + "\n".join(f"- {name}" for name in components)
    data = await _call(client, model, UNANSWERABLE_SYSTEM.format(language=_LANGUAGE[lang]), user)
    return _candidate({**data, "reference": ""}, lang, "unanswerable", (), model)


def to_golden_entries(candidates: Sequence[Candidate], *, start: int = 1) -> list[dict[str, object]]:
    entries: list[dict[str, object]] = []
    for number, c in enumerate(candidates, start=start):
        entry: dict[str, object] = {
            "id": f"d{number:03d}",
            "question": c.question,
            "lang": c.lang,
            "type": c.kind,
            "slice": c.slice,
            "gold": list(c.gold),
        }
        if c.reference:
            entry["reference"] = c.reference
        entries.append({**entry, "origin": "llm", "author": c.author, "reviewed": False})
    return entries


async def _call(client: LLMClient, model: str, system: str, user: str) -> dict[str, Any]:
    result = await client.structured_call(
        system=system,
        user=user,
        tool_name="draft_question",
        input_schema=DRAFT_SCHEMA,
        model=model,
        max_tokens=MAX_TOKENS,
    )
    return result.data


def _passage(doc: Document, label: str = "source") -> str:
    text = doc.text[:MAX_PASSAGE_CHARS]
    return f'<passage label="{label}" id="{doc.doc_id}" title="{doc.title}">\n{text}\n</passage>'


def _candidate(data: Mapping[str, Any], lang: str, kind: str, gold: tuple[str, ...], model: str) -> Candidate:
    reference = str(data.get("reference", "")).strip()
    return Candidate(
        question=str(data.get("question", "")).strip(),
        reference=reference or None,
        lang=lang,
        slice=str(data.get("slice", "concept")),
        kind=kind,
        gold=gold,
        author=model,
        usable=bool(data.get("usable", False)),
    )


def _is_compound(question: str) -> bool:
    if _COMPOUND.search(question):
        return True
    words = _words(question)
    return "ve" in words and sum(w in _TR_QUESTION_WORDS for w in words) >= 2


def _words(text: str) -> list[str]:
    return [w.lower() for w in _WORD.findall(text)]

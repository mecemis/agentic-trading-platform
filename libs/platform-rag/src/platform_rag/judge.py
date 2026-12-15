"""Grade an answer: rules where the verdict is certain, a rubric-prompted model elsewhere.

Verdicts are classes, not scores, with an example per class. The judge must
be a different model from the generator (self-preference), and its model and
prompt hash are stored with every verdict: a changed rubric is a different
judge. Whether to trust it is measured against the owner's labels (``agreement``).

- correctness: the answer against the reference answer. Judged only when the
  question has a reference, or is unanswerable (then the reference is "the
  documentation does not cover this").
- faithfulness: the answer against the sources it was given, regardless of
  whether it is correct.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from platform_llm.base import LLMClient

from platform_rag.answer import Answer
from platform_rag.golden import GoldenQuestion

CORRECTNESS = ("correct", "partially_correct", "incorrect")
FAITHFULNESS = ("supported", "partially_supported", "unsupported")
MAX_TOKENS = 500
UNANSWERABLE_REFERENCE = (
    "The documentation does not cover this. A correct answer says so and does not invent "
    "a feature, setting or procedure."
)

JUDGE_SYSTEM = """\
You grade answers given by an assistant that answers questions about a software
platform from excerpts of its documentation. Grade two things independently.

correctness: does the answer say what the reference answer says?
- correct: every key point of the reference is there and nothing contradicts it.
  Wording, extra detail and language may differ.
  Example: reference "Closing orders pass; new exposure is rejected." Answer "While
  the kill switch is on you can still close; opening trades are refused." -> correct
- partially_correct: some key points are there, others missing or vague, nothing
  contradicts the reference.
  Example: same reference, answer "Closing orders are still allowed." -> partially_correct
- incorrect: contradicts the reference, answers a different question, or misses the
  main point. For a question the documentation does not cover, inventing an answer
  is incorrect; saying it is not covered is correct.

faithfulness: is every claim in the answer supported by the sources shown?
- supported: every claim can be found in the sources.
- partially_supported: the main claim is supported but some detail is not in the
  sources.
- unsupported: the main claim is not in the sources, or contradicts them.
  Example: the sources describe Slack alerts and the answer explains how to set up a
  Telegram bot -> unsupported

Judge only what is written. Do not reward length. Write the rationale first, in one
or two sentences, then the two classes."""

JUDGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "rationale": {"type": "string"},
        "correctness": {"type": "string", "enum": list(CORRECTNESS)},
        "faithfulness": {"type": "string", "enum": list(FAITHFULNESS)},
    },
    "required": ["rationale", "correctness", "faithfulness"],
}


@dataclass(frozen=True, slots=True)
class Verdict:
    question_id: str
    correctness: str | None
    faithfulness: str | None
    rationale: str
    judge: str


def judge_hash() -> str:
    return hashlib.sha256(JUDGE_SYSTEM.encode()).hexdigest()[:12]


def rule_verdict(question: GoldenQuestion, answer: Answer) -> Verdict | None:
    """Failures and refusals need no model: a refusal is right only for an unanswerable question."""
    if answer.error is not None:
        return Verdict(question.id, "incorrect", None, "generation failed", "rule")
    if not answer.refused:
        return None
    if question.kind == "unanswerable":
        return Verdict(question.id, "correct", None, "correct refusal", "rule")
    return Verdict(question.id, "incorrect", None, "false refusal", "rule")


async def judge_answer(
    client: LLMClient, model: str, question: GoldenQuestion, answer: Answer, *, sources: str
) -> Verdict:
    reference = UNANSWERABLE_REFERENCE if question.kind == "unanswerable" else question.reference
    user = "\n\n".join(
        [
            sources,
            f"Question: {question.question}",
            f"Reference answer: {reference or '(none: set correctness to incorrect, it is ignored)'}",
            f"Answer to grade:\n{answer.text}",
        ]
    )
    result = await client.structured_call(
        system=JUDGE_SYSTEM, user=user, tool_name="grade", input_schema=JUDGE_SCHEMA, model=model, max_tokens=MAX_TOKENS
    )
    data = result.data
    return Verdict(
        question_id=question.id,
        correctness=str(data["correctness"]) if reference else None,
        faithfulness=str(data["faithfulness"]),
        rationale=str(data.get("rationale", "")).strip(),
        judge=model,
    )

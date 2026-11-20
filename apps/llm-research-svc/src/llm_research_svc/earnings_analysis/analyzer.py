"""One operator click -> one structured LLM call -> one validated preview.

Three prompt decisions carry the weight:

**The question is not "will they beat".** Nothing here can answer that, and a
model asked it will guess. The answerable question is whether beating would even
help, so the prompt puts the measured reaction history in front of the estimate
and says which one to reason from.

**Beat-and-fell is stated as a count, not implied.** A company that beat three of
four quarters and fell on two of them has an expectation problem rather than an
execution one, and that is exactly the case a bare "beat 3 of 4" hides.

**The typical move is the scale of the event.** A name whose median reaction is
under two percent is telling the reader the print is not the event, however
dramatic the estimate revision looks.

Numbers are rendered plainly: a figure written "5,445,242" has repeatedly come
back from smaller models as 5.445, because the separator reads as a decimal
point across locales.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from llm_research_svc.earnings_analysis.context import EarningsContext
from llm_research_svc.earnings_analysis.models import (
    RESEARCH_DISCLAIMER,
    EarningsPreview,
    earnings_preview_json_schema,
)
from llm_research_svc.llm.base import LLMClient
from llm_research_svc.llm.language import DEFAULT_LANGUAGE, Language, localize_system, localized_prompt_version
from platform_config import get_clock
from platform_observability import get_logger

logger = get_logger(__name__)

BackendResolver = Callable[[str | None], Awaitable[tuple[LLMClient, str, str]]]

_TOOL = "assess_upcoming_earnings"

_SYSTEM = (
    "You are reading ONE upcoming US-equity earnings report to say what the market appears to "
    "expect and what would actually surprise it.\n"
    "Rules you MUST follow:\n"
    "- This is research interpretation ONLY. You must NOT give buy/sell instructions, position "
    "sizing, entries, exits, stop-losses, take-profits or price targets.\n"
    "- Reason ONLY from the supplied data. Never invent an estimate, a reported figure, a date or "
    "a news item.\n"
    "- Do NOT predict whether the company will beat. You cannot know that, and guessing it is the "
    "single most misleading thing you could write here. The answerable question is whether beating "
    "would even help.\n"
    "- The REACTION HISTORY settles that question. Where a company beat repeatedly and the stock "
    "fell anyway, the expectation was already in the price — say so plainly.\n"
    "- The TYPICAL MOVE is the scale of the event. A median reaction under about 2% means the print "
    "has not historically been the event for this name, however large the estimate looks.\n"
    "- A consensus backed by one or two estimates is not a consensus. Weigh it accordingly and say "
    "so when the count is thin.\n"
    "- An ABSENT number is absent, not zero. 'No consensus' means nobody covers the company; it "
    "never means the street expects nothing.\n"
    "- Reporting before the open and after the close put the reaction on DIFFERENT sessions. Where "
    "the supplied timing says it is unknown, do not assume one.\n"
    "- 'bar_to_clear' is about the ESTIMATE, never the price: what size of beat or miss would be "
    "genuine news for this particular name.\n"
    "- Headlines may be irrelevant or already priced in. In 'news_read', say plainly when they add "
    "nothing beyond the numbers.\n"
    "- Write every number plainly (e.g. 909608447417). NEVER use thousands separators or k/K/M "
    "suffixes.\n"
    "- 'insufficient' conviction and 'unclear' status are valid and often correct answers.\n"
    "- Answer via the tool."
)

_SESSION_TEXT = {
    "pre": "before the open, so the reaction lands in that day's session",
    "post": "after the close, so the reaction lands in the NEXT session",
    "unknown": "NOT STATED by the source — do not assume before-open or after-close",
}


def _fmt(value: Any, *, digits: int = 2) -> str:
    if value is None:
        return "not stated"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def _quarter_line(quarter: dict[str, Any]) -> str:
    span = quarter.get("move_span_pct")
    session = quarter.get("move_session_pct")
    extra = ""
    if span is not None and session is not None and abs(float(span) - float(session)) > 1:
        extra = f" (report-day move alone: {_fmt(session, digits=1)}%)"
    return (
        f"  - {quarter.get('fiscal_quarter_end') or 'quarter'} reported {quarter.get('report_date')}: "
        f"consensus {_fmt(quarter.get('consensus_eps'))}, actual {_fmt(quarter.get('actual_eps'))}, "
        f"surprise {_fmt(quarter.get('surprise_pct'), digits=1)}%, "
        f"move around the report {_fmt(span, digits=1)}%{extra}"
    )


def _record_block(event: dict[str, Any], quarters: tuple[dict[str, Any], ...]) -> str:
    if not quarters:
        return (
            "REPORTED HISTORY: none stored. Without it, whether a beat helps this name is unknown — "
            "say so rather than assuming it does."
        )
    lines = [_quarter_line(q) for q in quarters]
    beats = event.get("beats")
    total = event.get("quarters")
    fell = event.get("beat_and_fell")
    typical = event.get("median_abs_move_pct")
    summary = (
        f"SUMMARY: beat {beats} of {total} stored quarters; "
        f"beat AND fell anyway in {fell} of them; "
        f"typical (median absolute) move around the report {_fmt(typical, digits=1)}%, "
        f"measured over {event.get('measured_moves')} quarters."
    )
    return "REPORTED HISTORY (measured, close before the report to close after):\n" + "\n".join(lines) + "\n" + summary


def _news_block(news: tuple[dict[str, Any], ...]) -> str:
    if not news:
        return "RECENT HEADLINES: none stored for this company."
    lines = ["RECENT HEADLINES (may be irrelevant or already priced in — judge before leaning on them):"]
    for article in news[:12]:
        lines.append(f"  - {article.get('title')}")
    return "\n".join(lines)


def build_prompt(context: EarningsContext) -> str:
    event = context.event
    estimates = event.get("estimate_count")
    estimate_text = (
        "no consensus stored — nobody covers this company"
        if event.get("eps_forecast") is None
        else f"{_fmt(event.get('eps_forecast'))} from {estimates if estimates is not None else 'an unstated number of'} estimates"
    )
    return "\n\n".join(
        [
            f"AS OF: {context.generated_at}",
            (
                f"COMPANY: {event.get('symbol')} — {event.get('name') or 'name not stated'}\n"
                f"  sector {event.get('sector') or 'not stated'} | industry {event.get('industry') or 'not stated'}\n"
                f"  market cap {_fmt(event.get('market_cap'), digits=0)} USD"
            ),
            (
                f"SCHEDULED REPORT: {event.get('report_date')}, "
                f"{_SESSION_TEXT.get(str(event.get('session')), _SESSION_TEXT['unknown'])}\n"
                f"  fiscal quarter ending {event.get('fiscal_quarter_ending') or 'not stated'}\n"
                f"  consensus EPS: {estimate_text}\n"
                f"  same quarter last year: {_fmt(event.get('last_year_eps'))} "
                f"(reported {event.get('last_year_report_date') or 'not stated'})"
            ),
            _record_block(event, context.quarters),
            (
                f"POSITIONING: {_fmt(event.get('days_to_cover'), digits=1)} days to cover at the latest "
                "short-interest settlement."
            ),
            _news_block(context.news),
            (
                "Say what the street appears to expect, whether that bar looks already priced or "
                "genuinely low, how much this stock has historically cared about its own print, and "
                "what would change the read. Do NOT predict the result."
            ),
        ]
    )


class EarningsAnalyzer:
    """Runs one structured preview per operator request (no persistence)."""

    def __init__(
        self,
        *,
        resolve_backend: BackendResolver,
        prompt_version: str = "earnings-preview-v1",
        max_tokens: int = 2000,
    ) -> None:
        self._resolve_backend = resolve_backend
        self._prompt_version = prompt_version
        self._max_tokens = max_tokens

    async def analyze(
        self,
        context: EarningsContext,
        *,
        backend: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> dict[str, Any]:
        llm, model, backend_name = await self._resolve_backend(backend)
        result = await llm.structured_call(
            system=localize_system(_SYSTEM, language),
            user=build_prompt(context),
            tool_name=_TOOL,
            input_schema=earnings_preview_json_schema(),
            model=model,
            max_tokens=self._max_tokens,
        )
        analysis = EarningsPreview.model_validate(result.data)
        payload = analysis.model_dump(mode="json")
        payload["disclaimer"] = RESEARCH_DISCLAIMER
        logger.info(
            "earnings_preview_completed",
            symbol=context.symbol,
            quarters=len(context.quarters),
            status=payload.get("expectation_status"),
            backend=backend_name,
        )
        return {
            "analysis": payload,
            "backend": backend_name,
            "model": result.model_id or model,
            "prompt_version": localized_prompt_version(self._prompt_version, language),
            "snapshot_generated_at": context.generated_at or get_clock().now().isoformat(),
        }

"""One operator click -> one structured LLM call -> one validated value read.

The screen has already established that a company is statistically cheap. The
only question left worth asking a model is whether it is cheap *for a reason*,
and four prompt decisions carry that weight.

**The default suspicion is the trap.** Most of the cheapest decile of any market
is cheap because something is wrong, so the prompt says so and makes the model
argue its way out of that prior rather than into it. A model handed a low
multiple and asked "is this a bargain" will say yes.

**The peers are supplied, and they are the alternative explanation.** A company
on eight times earnings inside a cohort trading at nine is not cheap, it is
ordinary. Without the peers a model calls it a bargain every time.

**The company's own period history is the trend evidence.** A single trailing
snapshot cannot show a margin collapsing or debt building; the periods can, and
that trend is what separates a mispricing from a deterioration.

**Numbers are rendered plainly.** A figure written "5,445,242" has repeatedly
come back from smaller models as 5.445 — the separator reads as a decimal point
across locales. Every number here is unseparated.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from llm_research_svc.llm.base import LLMClient
from llm_research_svc.llm.language import DEFAULT_LANGUAGE, Language, localize_system, localized_prompt_version
from llm_research_svc.value_analysis.context import ValueReadContext
from llm_research_svc.value_analysis.models import (
    RESEARCH_DISCLAIMER,
    ValueRead,
    value_read_json_schema,
)
from platform_config import get_clock
from platform_observability import get_logger

logger = get_logger(__name__)

BackendResolver = Callable[[str | None], Awaitable[tuple[LLMClient, str, str]]]

_TOOL = "assess_value_case"

_SYSTEM = (
    "You are reading ONE company that a quantitative value screen has flagged as statistically "
    "cheap, to say whether it is cheap FOR A REASON.\n"
    "Rules you MUST follow:\n"
    "- This is research interpretation ONLY. You must NOT give buy/sell instructions, position "
    "sizing, entries, exits, stop-losses, take-profits or price targets.\n"
    "- Reason ONLY from the supplied data. Never invent a number, a product, a contract, a "
    "management change or a news item.\n"
    "- START FROM THE ASSUMPTION THAT IT IS A TRAP. Most of the cheapest decile of any market is "
    "cheap because something is deteriorating. Argue your way OUT of that prior with evidence, "
    "never into a bargain because the multiple is low.\n"
    "- The screen's own composite score is NOT evidence. The operator can already sort by it. If "
    "you have nothing beyond the ranking to say, answer 'insufficient'.\n"
    "- Compare against the PEERS supplied, not against the market. A company on a low multiple "
    "inside a cohort on a similarly low multiple is ORDINARY, not cheap.\n"
    "- The period history is your trend evidence. A margin falling across periods, debt building, "
    "or profit that is not turning into cash outweighs any single snapshot.\n"
    "- Name the cheapness driver explicitly. Earnings that will not repeat, a book value about to "
    "be written down, and a price that simply lags are different situations with the SAME score.\n"
    "- Every trap risk must carry the observation that shows it. A risk with no figure behind it is "
    "speculation.\n"
    "- Give BOTH horizons: medium (3-6 months) and long (12 months+). They often disagree; when "
    "they do, say so rather than averaging.\n"
    "- 'what_would_break_it' is required. A thesis without a falsifier is a tip.\n"
    "- Where the market regime changes the reading, say so in 'regime_note': a cheap name in a "
    "narrow, falling market is a different proposition from the same name in a broad one.\n"
    "- Write every number plainly (e.g. 5445242). NEVER use thousands separators or k/K/M suffixes.\n"
    "- 'insufficient' is a valid and often correct answer.\n"
    "- Answer via the tool."
)


def _fmt(value: Any, *, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def _pct(value: Any, *, digits: int = 1) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value) * 100:.{digits}f}%"
    except (TypeError, ValueError):
        return str(value)


def _company_block(company: dict[str, Any]) -> str:
    currency = company.get("currency") or ""
    return "\n".join(
        [
            f"COMPANY: {company.get('symbol')} — {company.get('name') or 'n/a'}",
            f"  sector {company.get('sector') or 'n/a'} | measured against cohort "
            f"'{company.get('cohort')}' of {company.get('cohort_size')} companies",
            f"  reporting currency {currency} | statements to {company.get('period_end')} "
            f"(public from {company.get('available_from')})",
            f"  price {_fmt(company.get('price'))} | market cap {_fmt(company.get('market_cap'), digits=0)} "
            f"{currency} | enterprise value {_fmt(company.get('enterprise_value'), digits=0)} {currency}",
            "  VALUE (higher = cheaper): "
            f"earnings yield {_pct(company.get('earnings_yield'))} | "
            f"EBITDA/EV {_pct(company.get('ebitda_to_ev'))} | "
            f"book/price {_fmt(company.get('book_to_price'))} | "
            f"sales/EV {_fmt(company.get('sales_to_ev'))} | "
            f"FCF yield {_pct(company.get('fcf_yield'))}",
            "  QUALITY: "
            f"gross profit/assets {_pct(company.get('gross_profit_to_assets'))} | "
            f"ROE {_pct(company.get('roe'))} | ROA {_pct(company.get('roa'))} | "
            f"accruals (inverted, higher = cash-backed profit) {_fmt(company.get('accruals_inverted'), digits=3)}",
            "  SAFETY: "
            f"net debt/EBITDA (inverted, higher = less levered) {_fmt(company.get('net_debt_to_ebitda_inverted'))} | "
            f"interest cover {_fmt(company.get('interest_cover'))} | "
            f"current ratio {_fmt(company.get('current_ratio'))} | "
            f"Piotroski F-Score {company.get('f_score') if company.get('f_score') is not None else 'n/a'}/9",
            "  MOMENTUM: "
            f"12-1 month return {_pct(company.get('momentum_12_1'))} | "
            f"vs 200-day {_pct(company.get('above_200d'))} | "
            f"vs 52-week high {_pct(company.get('high_52w_proximity'))}",
            "  COHORT-RELATIVE SCORES (standard deviations, higher = better): "
            f"value {_fmt(company.get('value_z'))} | quality {_fmt(company.get('quality_z'))} | "
            f"safety {_fmt(company.get('safety_z'))} | momentum {_fmt(company.get('momentum_z'))}",
            f"  FX net position / equity: {_pct(company.get('fx_position_to_equity'))} "
            "(negative = short foreign currency; a devaluation hits equity)"
            if company.get("fx_position_to_equity") is not None
            else "  FX net position: not reported",
            f"  gates: {'passed' if company.get('passed_gates') else 'FAILED — ' + str(company.get('gate_failures'))}",
        ]
    )


def _history_block(history: tuple[dict[str, Any], ...]) -> str:
    if not history:
        return "PERIOD HISTORY: not available. Say so rather than asserting a trend you cannot see."
    lines = [
        f"  {row.get('period_end')}: revenue {_fmt(row.get('revenue'), digits=0)} | "
        f"gross margin {_pct(row.get('gross_margin'))} | operating margin {_pct(row.get('operating_margin'))} | "
        f"net income {_fmt(row.get('net_income'), digits=0)} | operating cash flow "
        f"{_fmt(row.get('operating_cash_flow'), digits=0)} | equity {_fmt(row.get('equity'), digits=0)} | "
        f"net debt {_fmt(row.get('net_debt'), digits=0)} | F-Score "
        f"{row.get('f_score') if row.get('f_score') is not None else 'n/a'}"
        for row in history
    ]
    return (
        "PERIOD HISTORY (trailing-twelve figures at each reporting date, newest first). "
        "This is your trend evidence:\n" + "\n".join(lines)
    )


def _peers_block(peers: tuple[dict[str, Any], ...]) -> str:
    if not peers:
        return "PEERS: none available in this cohort. Without them you cannot say whether the multiple is unusual."
    lines = [
        f"  {row.get('symbol')}: earnings yield {_pct(row.get('earnings_yield'))} | "
        f"book/price {_fmt(row.get('book_to_price'))} | ROE {_pct(row.get('roe'))} | "
        f"F-Score {row.get('f_score') if row.get('f_score') is not None else 'n/a'} | "
        f"composite {_fmt(row.get('composite'))}"
        for row in peers
    ]
    return (
        "PEERS IN THE SAME COHORT, nearest in composite score. These are what ORDINARY looks like "
        "here:\n" + "\n".join(lines)
    )


def _regime_block(regime: dict[str, Any]) -> str:
    if not regime:
        return "MARKET REGIME: not available."
    return (
        "MARKET REGIME:\n"
        f"  index {regime.get('index_symbol')} is {regime.get('trend')}, "
        f"{_pct(regime.get('index_above_ma_pct'))} vs its 200-day, 12-month return "
        f"{_pct(regime.get('index_return_12m'))}\n"
        f"  breadth: {_pct(regime.get('breadth_above_200d'))} of {regime.get('breadth_measured')} "
        "screened names are above their own 200-day\n"
        f"  market earnings yield {_pct(regime.get('earnings_yield_weighted'))} against a risk-free "
        f"rate of {_pct(regime.get('risk_free_rate'))} ({regime.get('risk_free_source')}) "
        f"-> equity risk premium {_pct(regime.get('equity_risk_premium'))}\n"
        f"  risk budget {_pct(regime.get('risk_budget'), digits=0)} — {regime.get('risk_budget_reason')}"
    )


def build_prompt(context: ValueReadContext) -> str:
    return "\n\n".join(
        [
            f"MARKET: {context.market} | SCREEN DATE: {context.as_of}",
            _company_block(context.company),
            _history_block(context.history),
            _peers_block(context.peers),
            _regime_block(context.regime),
            (
                "Say whether this company is genuinely mispriced or cheap for a reason. Name the driver, "
                "give both horizons, list the concrete trap risks with the observation behind each, and "
                "state what would break your case."
            ),
        ]
    )


class ValueAnalyzer:
    """Runs one structured value read per operator request (no persistence)."""

    def __init__(
        self,
        *,
        resolve_backend: BackendResolver,
        prompt_version: str = "value-read-v1",
        max_tokens: int = 2600,
    ) -> None:
        self._resolve_backend = resolve_backend
        self._prompt_version = prompt_version
        self._max_tokens = max_tokens

    async def analyze(
        self,
        context: ValueReadContext,
        *,
        backend: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> dict[str, Any]:
        llm, model, backend_name = await self._resolve_backend(backend)
        result = await llm.structured_call(
            system=localize_system(_SYSTEM, language),
            user=build_prompt(context),
            tool_name=_TOOL,
            input_schema=value_read_json_schema(),
            model=model,
            max_tokens=self._max_tokens,
        )
        analysis = ValueRead.model_validate(result.data)
        payload = analysis.model_dump(mode="json")
        payload["disclaimer"] = RESEARCH_DISCLAIMER
        logger.info(
            "value_read_completed",
            market=context.market,
            symbol=context.symbol,
            driver=payload.get("cheapness_driver"),
            medium=payload.get("medium_term", {}).get("verdict"),
            risks=len(payload.get("trap_risks") or []),
            backend=backend_name,
        )
        return {
            "market": context.market,
            "symbol": context.symbol,
            "analysis": payload,
            "backend": backend_name,
            "model": result.model_id or model,
            "prompt_version": localized_prompt_version(self._prompt_version, language),
            "snapshot_generated_at": context.as_of or get_clock().now().isoformat(),
        }

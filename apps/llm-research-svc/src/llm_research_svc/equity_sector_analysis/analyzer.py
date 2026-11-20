"""One operator click -> one structured LLM call -> one validated read.

Three prompt decisions carry the weight:

**The measured board goes in whole.** Relative strength, breadth, dispersion and
acceleration are all supplied, and the model is told they are measurements of
what already happened. Its job is the forward-looking part, reasoning AGAINST
those numbers — a model handed only a ranked list restates the ranking, which
tells the operator nothing they cannot already see on the page.

**Breadth is the crowding test.** A sector leading on price with 30% of its
members above their own 50-day is being carried by a handful of names, and that
is a materially different situation from the same move with 80% participation.
The prompt says so, because "which sector will gain" is exactly where that
distinction decides the answer.

**Numbers are rendered plainly.** A price written "5,445,242" has repeatedly come
back from smaller models as 5.445 — the separator reads as a decimal point across
locales. Every number here is unseparated.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from llm_research_svc.equity_sector_analysis.context import SectorBoardContext, SectorCompaniesContext
from llm_research_svc.equity_sector_analysis.models import (
    RESEARCH_DISCLAIMER,
    SectorCompanies,
    SectorOutlook,
    sector_companies_json_schema,
    sector_outlook_json_schema,
)
from llm_research_svc.llm.base import LLMClient
from llm_research_svc.llm.language import DEFAULT_LANGUAGE, Language, localize_system, localized_prompt_version
from platform_config import get_clock
from platform_observability import get_logger

logger = get_logger(__name__)

BackendResolver = Callable[[str | None], Awaitable[tuple[LLMClient, str, str]]]

_OUTLOOK_TOOL = "assess_sector_rotation"
_COMPANIES_TOOL = "assess_sector_companies"

_OUTLOOK_SYSTEM = (
    "You are reading a US-equity sector rotation board to say which sectors are gaining importance "
    "and which are losing it.\n"
    "Rules you MUST follow:\n"
    "- This is research interpretation ONLY. You must NOT give buy/sell instructions, position "
    "sizing, entries, exits, stop-losses, take-profits or price targets.\n"
    "- Reason ONLY from the supplied data. Never invent a number, a holding, an earnings figure or "
    "a news item.\n"
    "- Every figure supplied is a MEASUREMENT OF THE PAST. Your job is the forward-looking read, so "
    "reason against them: restating the ranking tells the operator nothing they cannot already see.\n"
    "- Every return is RELATIVE to the benchmark unless labelled otherwise. A sector up 4% while the "
    "benchmark is up 6% is a laggard.\n"
    "- BREADTH is the crowding test. A sector leading on price with a low share of members above "
    "their own 50-day is being carried by a few names; the same move with high breadth is "
    "participation. Say which one you are looking at.\n"
    "- Themes (semiconductors, biotech, defence, software, solar, clean energy, disruptive growth) "
    "are NOT sectors: their membership is a manager's selection, so they carry no breadth number. "
    "Do not infer one, and do not treat a theme as a partition of the market.\n"
    "- Give BOTH horizons for every sector you call: tactical (1-3 months) and thematic (6-12 "
    "months). They often disagree. When they do, say so and explain it rather than averaging.\n"
    "- Where you think the measured rotation is about to be wrong, put that in 'contrarian_note' "
    "explicitly rather than quietly ranking against it.\n"
    "- Headlines may be irrelevant or already priced in. In 'news_read', say plainly when they add "
    "nothing beyond the price data.\n"
    "- Write every number plainly (e.g. 5445242). NEVER use thousands separators or k/K/M suffixes.\n"
    "- 'insufficient' conviction is a valid and often correct answer.\n"
    "- Answer via the tool."
)

_COMPANIES_SYSTEM = (
    "You are reading the companies inside ONE US-equity sector to say which of them carry real "
    "potential and why.\n"
    "Rules you MUST follow:\n"
    "- This is research interpretation ONLY. No buy/sell instructions, no sizing, no entries, exits "
    "or stops, and NEVER a price target. 'Potential' is described in words and mechanisms, not in "
    "numbers you invent.\n"
    "- Reason ONLY from the supplied data. Never invent fundamentals, products, contracts or news.\n"
    "- Every company figure is measured against ITS OWN SECTOR, not the market. A name up 3% while "
    "its sector is up 11% is a laggard inside a strong sector, which is a different thing from a "
    "laggard in a weak one.\n"
    "- Rank by the strength of the CASE, not by the supplied score. The score is an ordering device "
    "the operator can already sort by; if your ranking merely reproduces it, you have added nothing.\n"
    "- Every name you rank must carry what would BREAK the case. A ranked list without a falsifier "
    "is a tip sheet.\n"
    "- Distance to the 52-week high cuts both ways: far below it is a broken name, exactly at it is "
    "one with no room. Neither is automatically the opportunity.\n"
    "- Short interest is fuel for a move, never a reason to expect one. It can support a case, it "
    "cannot be the case.\n"
    "- Put names whose numbers look strong but whose evidence does not support them in 'avoid'.\n"
    "- Write every number plainly (e.g. 311000000000). NEVER use thousands separators or suffixes.\n"
    "- Answer via the tool."
)


def _fmt(value: Any, *, digits: int = 1) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def _sector_line(sector: dict[str, Any]) -> str:
    relative = sector.get("relative") or {}
    kind = "THEME" if sector.get("is_theme") else "SECTOR"
    breadth = sector.get("breadth")
    breadth_text = (
        "breadth n/a (theme: membership is a manager's selection)"
        if sector.get("is_theme")
        else (
            f"breadth {_fmt(breadth if breadth is None else breadth * 100, digits=0)}% of {sector.get('members')} members above their 50-day"
        )
    )
    dispersion = sector.get("dispersion")
    return (
        f"  [{kind}] {sector.get('label')} ({sector.get('key')}, {sector.get('etf')})\n"
        f"    relative to benchmark: 1m {_fmt(relative.get('1m'))}pp | 3m {_fmt(relative.get('3m'))}pp | "
        f"6m {_fmt(relative.get('6m'))}pp | 12m {_fmt(relative.get('12m'))}pp\n"
        f"    acceleration {_fmt(sector.get('acceleration'))}pp (1m relative minus 3m relative)\n"
        f"    trend: {'above' if sector.get('above_fast_ma') else 'below'} its 50-day, "
        f"{'above' if sector.get('above_slow_ma') else 'below'} its 200-day\n"
        f"    {breadth_text}"
        + (f"\n    member dispersion (p75-p25 of 3m returns): {_fmt(dispersion)}pp" if dispersion is not None else "")
        + f"\n    ordering score {_fmt(sector.get('score'), digits=3)} (0.5 = moving with the market)"
    )


def _news_block(news: tuple[dict[str, Any], ...]) -> str:
    if not news:
        return "RECENT HEADLINES: none stored for this period."
    lines = ["RECENT HEADLINES (may be irrelevant or already priced in — judge before leaning on them):"]
    for article in news[:20]:
        lines.append(f"  - {article.get('title')}")
    return "\n".join(lines)


def build_outlook_prompt(context: SectorBoardContext) -> str:
    benchmark = context.benchmark_returns
    coverage = context.coverage
    board = "\n".join(_sector_line(s) for s in context.sectors)
    return "\n\n".join(
        [
            f"AS OF: {context.generated_at}",
            (
                f"BENCHMARK ({context.benchmark}) absolute returns: "
                f"1m {_fmt(benchmark.get('1m'))}% | 3m {_fmt(benchmark.get('3m'))}% | "
                f"6m {_fmt(benchmark.get('6m'))}% | 12m {_fmt(benchmark.get('12m'))}%"
            ),
            (
                f"MEASUREMENT BASE: {coverage.get('symbols')} symbols, {coverage.get('bars')} adjusted daily bars, "
                f"newest session {coverage.get('newest_session')}. Prices are split- and dividend-adjusted, "
                "so multi-month comparisons are like for like."
            ),
            f"SECTOR AND THEME BOARD (every figure is a measurement of the past):\n{board}",
            _news_block(context.news),
            (
                "Call every sector and theme on BOTH horizons, name which gain and which fade, and state "
                "where you think the measured rotation is about to be wrong."
            ),
        ]
    )


def _company_line(index: int, company: dict[str, Any]) -> str:
    relative = company.get("relative_to_sector") or {}
    cap = company.get("market_cap")
    cap_text = "n/a" if cap is None else f"{float(cap):.0f}"
    return (
        f"{index}. {company.get('symbol')} — {company.get('name') or 'n/a'} ({company.get('industry') or 'n/a'})\n"
        f"   market cap {cap_text} USD | last close {_fmt(company.get('last_close'), digits=2)}\n"
        f"   vs its OWN sector: 1m {_fmt(relative.get('1m'))}pp | 3m {_fmt(relative.get('3m'))}pp | "
        f"6m {_fmt(relative.get('6m'))}pp\n"
        f"   {_fmt(company.get('distance_to_52w_high_pct'))}% below its 52-week high | "
        f"{'above' if company.get('above_fast_ma') else 'below'} its 50-day\n"
        f"   volume {_fmt(company.get('volume_surge'), digits=2)}x its trailing median | "
        f"average daily dollar volume {_fmt(company.get('adv_usd'), digits=0)}\n"
        f"   short interest: {_fmt(company.get('days_to_cover'), digits=1)} days to cover, "
        f"{_fmt(company.get('short_interest_chg_pct'))}% change since the previous settlement\n"
        f"   ordering score {_fmt(company.get('score'), digits=3)}"
    )


def build_companies_prompt(context: SectorCompaniesContext, *, limit: int = 30) -> str:
    sector = context.sector
    relative = sector.get("relative") or {}
    members = "\n".join(_company_line(i + 1, c) for i, c in enumerate(context.companies[:limit]))
    breadth = sector.get("breadth")
    return "\n\n".join(
        [
            f"AS OF: {context.generated_at}",
            (
                f"SECTOR: {sector.get('label')} ({sector.get('key')}, proxy {sector.get('etf')})\n"
                f"  relative to the benchmark: 1m {_fmt(relative.get('1m'))}pp | 3m {_fmt(relative.get('3m'))}pp | "
                f"6m {_fmt(relative.get('6m'))}pp\n"
                f"  breadth {_fmt(None if breadth is None else breadth * 100, digits=0)}% of "
                f"{sector.get('members')} members above their own 50-day\n"
                f"  member dispersion (p75-p25 of 3m returns): {_fmt(sector.get('dispersion'))}pp"
            ),
            (
                f"MEMBERS, ranked by the measured ordering score ({len(context.companies)} scored, "
                f"showing {min(limit, len(context.companies))}). Every figure is measured against THIS "
                f"sector, not the market:\n{members}"
            ),
            _news_block(context.news),
            (
                "Rank the names whose CASE is strongest, say what could re-rate each one and over roughly "
                "what horizon, and give what would break it. Where the sector's move is carried by a few "
                "names rather than shared, say so in 'sector_read'."
            ),
        ]
    )


class EquitySectorAnalyzer:
    """Runs one structured analysis per operator request (no persistence)."""

    def __init__(
        self,
        *,
        resolve_backend: BackendResolver,
        prompt_version: str = "equity-sector-v1",
        max_tokens: int = 2600,
    ) -> None:
        self._resolve_backend = resolve_backend
        self._prompt_version = prompt_version
        self._max_tokens = max_tokens

    async def analyze_board(
        self,
        context: SectorBoardContext,
        *,
        backend: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> dict[str, Any]:
        llm, model, backend_name = await self._resolve_backend(backend)
        result = await llm.structured_call(
            system=localize_system(_OUTLOOK_SYSTEM, language),
            user=build_outlook_prompt(context),
            tool_name=_OUTLOOK_TOOL,
            input_schema=sector_outlook_json_schema(),
            model=model,
            max_tokens=self._max_tokens,
        )
        analysis = SectorOutlook.model_validate(result.data)
        payload = analysis.model_dump(mode="json")
        payload["disclaimer"] = RESEARCH_DISCLAIMER
        logger.info(
            "equity_sector_outlook_completed",
            sectors=len(context.sectors),
            gaining=len(payload.get("gaining") or []),
            backend=backend_name,
        )
        return {
            "analysis": payload,
            "backend": backend_name,
            "model": result.model_id or model,
            "prompt_version": localized_prompt_version(self._prompt_version, language),
            "snapshot_generated_at": context.generated_at or get_clock().now().isoformat(),
        }

    async def analyze_companies(
        self,
        context: SectorCompaniesContext,
        *,
        backend: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> dict[str, Any]:
        llm, model, backend_name = await self._resolve_backend(backend)
        result = await llm.structured_call(
            system=localize_system(_COMPANIES_SYSTEM, language),
            user=build_companies_prompt(context),
            tool_name=_COMPANIES_TOOL,
            input_schema=sector_companies_json_schema(),
            model=model,
            max_tokens=self._max_tokens,
        )
        analysis = SectorCompanies.model_validate(result.data)
        payload = analysis.model_dump(mode="json")
        payload["disclaimer"] = RESEARCH_DISCLAIMER
        logger.info(
            "equity_sector_companies_completed",
            sector=context.sector.get("key"),
            ranked=len(payload.get("companies") or []),
            backend=backend_name,
        )
        return {
            "sector_key": context.sector.get("key"),
            "analysis": payload,
            "backend": backend_name,
            "model": result.model_id or model,
            "prompt_version": localized_prompt_version(f"{self._prompt_version}-companies", language),
            "snapshot_generated_at": context.generated_at or get_clock().now().isoformat(),
        }

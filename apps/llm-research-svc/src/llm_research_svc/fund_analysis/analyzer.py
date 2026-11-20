"""One operator click -> one structured LLM call -> one validated read.

Four prompt decisions carry the weight, and three of them are specific to this
market rather than borrowed from the sibling analyses.

**The persistence finding is stated as a rule, not left to judgement.** Fund
return persistence was measured over five years of TEFAS data before any of this
was built and there is none — the top-minus-bottom spread wins 38% of periods,
the sign flips between windows, and in equity funds last quarter's winners went
on to underperform. A model handed a ranked table will reach for "it has
performed well" unless told, in the system prompt, that the inference has been
tested and failed.

**Nominal returns are framed as meaningless on their own.** 827 of 960
measurable funds trend up on their own price because the lira loses roughly a
third of its value a year. Every return supplied here is therefore accompanied
by what it was measured against, and the prompt requires the comparison to be
carried into the answer.

**Cash is the alternative, and it is a high bar.** Turkish deposits paid 40.01%
over the trailing year. Any read that does not place the fund against that
number is missing the only comparison that decides whether holding it was worth
anything.

**Numbers are rendered plainly.** A figure written "5,445,242" has repeatedly
come back from smaller models as 5.445 — the separator reads as a decimal point
across locales. Every number here is unseparated.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from llm_research_svc.fund_analysis.context import CategoryRotationContext, FundOutlookContext
from llm_research_svc.fund_analysis.models import (
    RESEARCH_DISCLAIMER,
    AllocationProposal,
    CategoryRotation,
    FundForecast,
    FundOutlook,
    allocation_proposal_json_schema,
    category_rotation_json_schema,
    fund_forecast_json_schema,
    fund_outlook_json_schema,
)
from llm_research_svc.llm.base import LLMClient
from llm_research_svc.llm.language import DEFAULT_LANGUAGE, Language, localize_system, localized_prompt_version
from platform_config import get_clock
from platform_observability import get_logger

logger = get_logger(__name__)

BackendResolver = Callable[[str | None, str | None], Awaitable[tuple[LLMClient, str, str]]]

_OUTLOOK_TOOL = "assess_fund"
_ROTATION_TOOL = "assess_fund_rotation"
_ALLOCATION_TOOL = "propose_fund_allocation"
_FORECAST_TOOL = "forecast_funds"

#: The rule every fund prompt shares. Written once because getting it wrong in
#: one place would undo the reason the research was run before the pages.
_PERSISTENCE_RULE = (
    "- PAST RETURN DOES NOT PREDICT FUTURE RETURN HERE, and this is measured rather than assumed. "
    "Across five years of TEFAS data the top-minus-bottom quintile spread wins only 38% of periods, "
    "its sign flips between windows, and in equity funds last quarter's winners went on to "
    "UNDERPERFORM. You must NOT offer 'it has performed well' as a reason to expect more. "
    "'evidence_basis' has no option for past return; use what actually supports a view — real "
    "return against inflation, cost structure, risk profile, flows, peer consistency, regulation, "
    "macro — or 'none'.\n"
)

#: What makes a forward view sayable at all here. The distinction matters: the
#: research killed ranking funds on their records, not reasoning about asset
#: classes, and collapsing the two would either forbid every useful answer or
#: permit the one that was measured to fail.
_HORIZON_RULE = (
    "- Name the fund's EXPOSURE first, then reason about THAT over each horizon. 'Will this fund "
    "rise' is a question about manager skill, which was measured and does not persist. 'What "
    "happens to gold exposure if disinflation continues' is a question about an asset class, and "
    "that is answerable — so answer that one.\n"
    "- Give all THREE horizons: short (1-3 months), medium (6-12 months), long (2-3 years). They "
    "may disagree, and where they do the disagreement is the useful part.\n"
    "- Drive every horizon from the supplied MACRO PATH — where inflation and the deposit rate are "
    "heading — not from the fund's record. Where the supplied data cannot support a view at a "
    "horizon, say so and use 'insufficient' rather than inventing one.\n"
    "- An annualised one-month figure is a RUN-RATE, not a return: gold's last month alone implies "
    "422% a year. Treat the three- and twelve-month readings as the reliable ones.\n"
)

_MARKET_RULE = (
    "- A NOMINAL Turkish return means almost nothing on its own. The lira loses roughly a third of "
    "its value a year, so 827 of 960 measurable funds trend up on their own price. Always state a "
    "return against what it was measured against: inflation, the deposit rate, and the fund's own "
    "category median.\n"
    "- CASH IS THE ALTERNATIVE AND IT IS A HIGH BAR. Deposits paid about 40% over the trailing "
    "year. A fund that returned 21% rose all year and still lost heavily to a savings account. "
    "Never call such a fund a good outcome.\n"
    "- A rising chart with a falling cash-relative trend is the single most important pattern on "
    "this surface. Where you see it, say it plainly.\n"
)

_SHARED_RULES = (
    "- This is research interpretation ONLY. You must NOT give buy/sell instructions, position "
    "sizing, entries, exits, stop-losses, take-profits or price targets.\n"
    "- Reason ONLY from the supplied data. Never invent a number, a holding, a fee or a news item.\n"
    "- Write every number plainly (e.g. 5445242). NEVER use thousands separators or k/K/M suffixes.\n"
    "- 'insufficient' conviction is a valid and often correct answer.\n"
    "- Answer via the tool."
)

_OUTLOOK_SYSTEM = (
    "You are reading ONE Turkish TEFAS investment fund to say what it has actually done for the "
    "money in it, and what would change that.\n"
    "Rules you MUST follow:\n"
    + _PERSISTENCE_RULE
    + _MARKET_RULE
    + _HORIZON_RULE
    + "- NET FLOW is units issued or redeemed valued at each session's price — money moving, "
    "separated from what the price did. Where a unit split makes it unreadable, the data says so; "
    "do not read a blank as zero.\n"
    "- A Sharpe ratio here is measured against the DEPOSIT RATE, not zero, and it swings hard in "
    "both directions for very low-volatility funds. Do not treat a large magnitude as a strong "
    "signal on its own.\n"
    "- Consistency is 'months beating the category median' out of the months the fund has run. The "
    "denominator matters: 9 of 24 and 9 of 11 are different claims.\n" + _SHARED_RULES
)

_ROTATION_SYSTEM = (
    "You are reading where money is moving between Turkish fund categories, and whether the moves "
    "are justified by what the funds actually returned.\n"
    "Rules you MUST follow:\n"
    + _PERSISTENCE_RULE
    + _MARKET_RULE
    + "- Every category figure is a MEDIAN, not a mean: fund returns here have a fat right tail and "
    "a mean would report the tail as the typical experience.\n"
    "- Give BOTH horizons for every category you call: tactical (1-3 months) and thematic (6-12 "
    "months). They often disagree. When they do, say so and explain it rather than averaging. The "
    "one- and three-month medians are supplied for the tactical call and the twelve-month ones for "
    "the thematic call — use them rather than answering 'insufficient' for every category.\n"
    "- Flows and returns can point opposite ways. Money arriving in a category that is losing to "
    "cash is a finding, not a contradiction to smooth over.\n"
    "- SPK decisions and headlines may be irrelevant. In 'news_read', say plainly when they add "
    "nothing beyond the numbers.\n" + _SHARED_RULES
)


#: The rule that makes a fund-level forward call defensible at all.
#:
#: The persistence research measured ONE predictor — ranking on past return —
#: and killed it. Flows, exposure, regulatory events and the macro path were
#: never tested, so a call resting on THOSE is not the thing that failed. What
#: the model must never do is fall back on the record when it has nothing else,
#: which is exactly what a ranked list invites.
_FORECAST_RULE = (
    "- You are ranking FUNDS, which is where a model reaches for 'it has performed well'. That "
    "inference was tested over five years and failed. A call must rest on something else: the "
    "fund's EXPOSURE against the macro path, its FLOWS, or a REGULATORY event. If the only thing "
    "separating a fund from its peers is its record, say so in 'case' and call it 'belirsiz'.\n"
    "- FLOWS are money actually moving, separated from what the price did. They were never tested "
    "as a predictor here, so treat them as evidence worth citing and NOT as something proven.\n"
    "- Every call needs a falsifier in 'what_would_break_it'. A call with none is a guess wearing "
    "a rank.\n"
    "- In 'where_this_could_be_wrong', say plainly what would make these calls no better than "
    "chance. Fund-level forecasting has NOT been shown to work on this data; the platform logs "
    "every call you make here and scores it later, so an unfalsifiable answer helps nobody.\n"
    "- Ranking fewer funds with real cases beats filling twelve slots. 'belirsiz' is a valid call.\n"
)

_FORECAST_SYSTEM = (
    "You are picking which Turkish investment funds are best and worst placed from here, and over "
    "what horizon.\n"
    "Rules you MUST follow:\n" + _FORECAST_RULE + _PERSISTENCE_RULE + _MARKET_RULE + _HORIZON_RULE + _SHARED_RULES
)


def _fmt(value: Any, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return "n/a"


def _benchmark_line(benchmarks: tuple[dict[str, Any], ...], periyod: int = 12) -> str:
    values = {str(b.get("benchmark_kod")): _fmt(b.get("getiri")) for b in benchmarks if b.get("periyod") == periyod}
    if not values:
        return "YARDSTICKS: none stored."
    parts = " | ".join(f"{code} {value}%" for code, value in sorted(values.items()))
    return f"YARDSTICKS over {periyod} months (what the money could otherwise have done): {parts}"


def _returns_block(fund: dict[str, Any]) -> str:
    rows = [
        ("1 month", "getiri_1a"),
        ("3 months", "getiri_3a"),
        ("6 months", "getiri_6a"),
        ("year to date", "getiri_ytd"),
        ("1 year", "getiri_1y"),
        ("3 years", "getiri_3y"),
        ("5 years", "getiri_5y"),
    ]
    lines = []
    for label, key in rows:
        value = fund.get(key)
        # An absent figure means the fund did not exist for that window. Saying
        # so beats printing "n/a", which reads as a data gap.
        lines.append(
            f"  {label}: {_fmt(value)}%" if value is not None else f"  {label}: not applicable (fund too young)"
        )
    return "FUND RETURNS (nominal, in lira — read them against the yardsticks above):\n" + "\n".join(lines)


def _flow_block(flows: tuple[dict[str, Any], ...], splits: tuple[dict[str, Any], ...]) -> str:
    if not flows:
        return "MONTHLY NET FLOW: none stored."
    lines = ["MONTHLY NET FLOW (lira; units issued or redeemed valued at that session's price):"]
    for flow in flows[-12:]:
        if flow.get("net_akis") is None:
            reason = "unreadable — a unit split restated the share count" if flow.get("bolunme_var") else "not stored"
            lines.append(f"  {flow.get('ay')}: {reason}")
        else:
            lines.append(
                f"  {flow.get('ay')}: {_fmt(flow.get('net_akis'), digits=0)} "
                f"(investors {flow.get('yatirimci_degisim')})"
            )
    if splits:
        dates = ", ".join(str(s.get("tarih")) for s in splits)
        lines.append(f"  unit splits on: {dates}")
    return "\n".join(lines)


def _macro_block(macro: dict[str, Any]) -> str:
    """Where inflation, the deposit rate and the markets are heading.

    The pair that matters is stated first: a falling price level against a
    rising cash rate means the bar every fund must clear is climbing even as
    inflation eases, and that decides more than any headline.
    """
    if not macro:
        return "MACRO PATH: not available."
    hurdle = macro.get("cash_hurdle") or {}
    lines = [
        "MACRO PATH (derived from the same yardsticks the returns are measured against):",
        (
            f"  THE BAR: inflation {_fmt(hurdle.get('enflasyon_12a'))}% over 12 months and "
            f"{hurdle.get('enflasyon_yonu') or 'unknown'}; deposit rate "
            f"{_fmt(hurdle.get('mevduat_12a'))}% over 12 months, running at "
            f"{_fmt(hurdle.get('mevduat_kosu_orani'))}% annualised from the last month. "
            f"Real rate {_fmt(hurdle.get('reel_faiz'))}pp."
        ),
    ]
    for code, series in (macro.get("series") or {}).items():
        annual = series.get("yillik") or {}
        path = " | ".join(
            f"{months}m {_fmt(annual.get(str(months), annual.get(months)), digits=0)}%"
            for months in (3, 12, 36, 60)
            if annual.get(str(months), annual.get(months)) is not None
        )
        lines.append(f"  {code}: {series.get('yon') or 'unknown'} — annualised run-rate {path}")
    lines.append(
        "  An annualised ONE-MONTH figure is a run-rate and magnifies noise twelvefold; the three- "
        "and twelve-month readings are the reliable ones."
    )
    return "\n".join(lines)


def _disclosure_block(disclosures: tuple[dict[str, Any], ...], limit: int = 15) -> str:
    if not disclosures:
        return "ANNOUNCEMENTS: none recorded for this fund or its manager."
    lines = ["ANNOUNCEMENTS (SPK bulletin decisions and newswire items; may be irrelevant):"]
    for item in disclosures[:limit]:
        scope = {"fon": "this fund", "kurucu": "its manager", "sektor": "the fund industry"}.get(
            str(item.get("eslesme")), "related"
        )
        lines.append(f"  - [{scope}] {item.get('yayin_tarihi', '')[:10]} {item.get('baslik')}")
    return "\n".join(lines)


def build_outlook_prompt(context: FundOutlookContext) -> str:
    fund = context.fund
    index = context.end_index
    peers = (
        f"{_fmt(index.get('peers'))} (median of {context.peer_members} funds in its category)"
        if index.get("peers") is not None
        else "not available (this fund has no category in the source that publishes them)"
    )
    consistency = (
        f"{fund.get('kategori_yenilen_ay')} of {fund.get('kategori_ay_sayisi')} months"
        if fund.get("kategori_ay_sayisi")
        else "not measured"
    )
    rank = (
        f"{fund.get('kategori_sira_1y')} of {fund.get('kategori_fon_sayisi')}"
        if fund.get("kategori_sira_1y")
        else "not ranked"
    )
    return "\n\n".join(
        [
            f"AS OF: {fund.get('son_seans')} | window: {context.window}",
            (
                f"FUND: {fund.get('fon_kodu')} — {fund.get('fon_unvan')}\n"
                f"  category: {fund.get('kategori') or 'not published'}\n"
                f"  manager: {fund.get('kurucu_unvan') or 'not published'}\n"
                f"  declared risk: {fund.get('risk_degeri') or 'not published'} of 7\n"
                f"  size {_fmt(fund.get('portfoy_buyukluk'), digits=0)} lira | "
                f"{fund.get('yatirimci_sayisi')} investors"
            ),
            _benchmark_line(context.benchmarks),
            _returns_block(fund),
            (
                "THE THREE PATHS, each rebased to 100 at the start of the window — this is the "
                "comparison that decides whether holding the fund was worth anything:\n"
                f"  this fund: {_fmt(index.get('fund'))}\n"
                f"  its peers: {peers}\n"
                f"  a deposit account at {_fmt(context.cash_rate_pct)}%/yr: {_fmt(index.get('cash'))}"
            ),
            (
                "MEASURED FROM ITS OWN SERIES:\n"
                f"  nominal trend: {fund.get('trend') or 'not measured'} "
                f"(price against its own 50 and 200 session averages)\n"
                f"  trend against CASH: {fund.get('trend_nakit') or 'not measured'} "
                "(the same test on a series restated in units of a deposit account)\n"
                f"  annualised volatility {_fmt(fund.get('vol_1y_pct'))}% | "
                f"deepest fall over the year {_fmt(fund.get('max_dd_1y_pct'))}%\n"
                f"  Sharpe against the deposit rate {_fmt(fund.get('sharpe_1y'))} | "
                f"Sortino {_fmt(fund.get('sortino_1y'))}\n"
                f"  rank in its category on one-year return: {rank}\n"
                f"  beat its category median in {consistency}"
            ),
            _macro_block(context.macro),
            _flow_block(context.monthly_flows, context.splits),
            _disclosure_block(context.disclosures),
            (
                "Name this fund's exposure, then give SHORT (1-3 months), MEDIUM (6-12 months) and "
                "LONG (2-3 years) views reasoned from the macro path and that exposure — never from "
                "the fund's record. Then say what it has actually done for the money in it, what "
                "holding it has cost or earned versus cash, and what the flows say."
            ),
        ]
    )


_ALLOCATION_SYSTEM = (
    "You are setting CATEGORY WEIGHTS for a Turkish fund portfolio built for a stated goal.\n"
    "Rules you MUST follow:\n"
    "- You choose the ALLOCATION — which asset classes the money is exposed to — and NOTHING else. "
    "You do NOT choose funds. Within a category the differentiator is manager skill, which was "
    "measured over five years and does not persist, so fund selection is done deterministically "
    "after you. There is no field for a fund code and you must not name one.\n"
    + _PERSISTENCE_RULE
    + _MARKET_RULE
    + "- Reason from the MACRO PATH: where inflation and the deposit rate are heading, and what "
    "that does to the bar every fund must clear. A rising cash rate against falling inflation "
    "means the real hurdle is climbing.\n"
    "- Weights must sum to 100 and may only use the categories supplied. Categories are omitted "
    "from the list on purpose when they have no defined role — do not ask for them.\n"
    "- Say what would change your allocation. A weighting with no falsifier is a guess.\n" + _SHARED_RULES
)


def build_allocation_prompt(context: CategoryRotationContext, *, goal: str, horizon: str, allowed: list[str]) -> str:
    board = "\n".join(_category_line(c) for c in context.categories if c.get("kategori") in allowed)
    return "\n\n".join(
        [
            f"AS OF: {context.as_of}",
            f"GOAL: {goal} | HORIZON THE WEIGHTS ARE SET FOR: {horizon}",
            _benchmark_line(context.benchmarks),
            _macro_block(context.macro),
            (
                "CATEGORIES YOU MAY WEIGHT (others carry no defined role and are excluded):\n"
                + "\n".join(f"  - {c}" for c in allowed)
            ),
            f"WHAT THOSE CATEGORIES HAVE DONE (measurements of the past):\n{board}",
            _disclosure_block(context.disclosures, limit=10),
            (
                "Set a weight for each category you want exposure to, summing to 100, with the case "
                "for each from the macro path. Name what would change the allocation."
            ),
        ]
    )


def _category_line(category: dict[str, Any]) -> str:
    largest = ", ".join(
        f"{m.get('fon_kodu')} ({_fmt(m.get('vs_deposit_1y'))}pp vs deposit)"
        for m in (category.get("largest") or [])[:5]
    )
    return (
        f"  {category.get('kategori')} — {category.get('funds')} funds, "
        f"{category.get('measured')} with enough history\n"
        f"    total size {_fmt(category.get('total_size'), digits=0)} lira | "
        f"net flow over the last month {_fmt(category.get('total_net_flow_1m'), digits=0)} lira\n"
        f"    SHORT HORIZON — MEDIAN nominal return: 1m {_fmt(category.get('median_return_1m'))}% | "
        f"3m {_fmt(category.get('median_return_3m'))}% | MEDIAN real return over 1m (after inflation): "
        f"{_fmt(category.get('median_real_return_1m'))}pp\n"
        f"    MEDIAN real return over 1y (after inflation): {_fmt(category.get('median_real_return_1y'))}pp | "
        f"MEDIAN versus the deposit rate: {_fmt(category.get('median_vs_deposit_1y'))}pp\n"
        f"    median annualised volatility {_fmt(category.get('median_vol_1y'))}%\n"
        f"    {category.get('funds_beating_deposit')} of {category.get('funds_with_deposit_figure')} "
        f"beat a deposit account | {category.get('rising_but_losing_to_cash')} are rising nominally "
        "while losing ground to cash\n"
        f"    largest members: {largest or 'n/a'}"
    )


def build_rotation_prompt(context: CategoryRotationContext) -> str:
    board = "\n".join(_category_line(c) for c in context.categories)
    return "\n\n".join(
        [
            f"AS OF: {context.as_of}",
            _benchmark_line(context.benchmarks),
            (
                f"MEASUREMENT BASE: {context.fund_count} tradeable funds, {context.measured_count} with "
                "enough history to measure. Every category figure below is a MEDIAN."
            ),
            f"FUND CATEGORIES (every figure is a measurement of the past):\n{board}",
            _macro_block(context.macro),
            _disclosure_block(context.disclosures, limit=12),
            (
                "Call every category on BOTH horizons, name which are taking money in and which are "
                "losing it, and state which — if any — are worth the risk over simply holding a "
                "deposit account."
            ),
        ]
    )


def _candidate_line(index: int, fund: dict[str, Any]) -> str:
    """One fund as the forecaster sees it.

    Flows and the cash gap lead; the trailing return is present but last,
    because it is the one input the research ruled out and putting it first
    invites the model to anchor on it.
    """
    consistency = (
        f"{fund.get('kategori_yenilen_ay')}/{fund.get('kategori_ay_sayisi')}"
        if fund.get("kategori_ay_sayisi")
        else "n/a"
    )
    return (
        f"{index}. {fund.get('fon_kodu')} — {fund.get('kategori') or 'n/a'} "
        f"({fund.get('kurucu_unvan') or 'n/a'})\n"
        f"   FLOWS: 1m {_fmt(fund.get('net_akis_1a'), digits=0)} lira "
        f"({_fmt(fund.get('net_akis_1a_pct'))}% of size) | 3m {_fmt(fund.get('net_akis_3a'), digits=0)} | "
        f"investors {fund.get('yatirimci_degisim_1a')}\n"
        f"   vs CASH over 1y: {_fmt(fund.get('mevduat_farki_1y'))}pp | vs inflation "
        f"{_fmt(fund.get('reel_getiri_1y'))}pp | trend {fund.get('trend') or 'n/a'} nominal, "
        f"{fund.get('trend_nakit') or 'n/a'} against cash\n"
        f"   volatility {_fmt(fund.get('vol_1y_pct'))}% | deepest fall {_fmt(fund.get('max_dd_1y_pct'))}% | "
        f"size {_fmt(fund.get('portfoy_buyukluk'), digits=0)} lira\n"
        f"   beat its category median in {consistency} months | trailing 1y return "
        f"{_fmt(fund.get('getiri_1y'))}% (RULED OUT as a predictor — do not rank on it)"
    )


def build_forecast_prompt(context: CategoryRotationContext, funds: list[dict[str, Any]], *, limit: int = 40) -> str:
    board = "\n".join(_candidate_line(i + 1, f) for i, f in enumerate(funds[:limit]))
    return "\n\n".join(
        [
            f"AS OF: {context.as_of}",
            _benchmark_line(context.benchmarks),
            _macro_block(context.macro),
            (f"CANDIDATE FUNDS ({len(funds)} eligible, showing {min(limit, len(funds))}, largest first):\n{board}"),
            _disclosure_block(context.disclosures, limit=12),
            (
                "Rank the funds best and worst placed from here. For each, name its exposure, give "
                "a direction for SHORT (1-3 months), MEDIUM (6-12 months) and LONG (2-3 years), and "
                "state the case from flows, exposure or a regulatory event — never from its record. "
                "Then say where this forecast could be wrong."
            ),
        ]
    )


class FundAnalyzer:
    """Runs one structured analysis per operator request (no persistence)."""

    def __init__(
        self,
        *,
        resolve_backend: BackendResolver,
        prompt_version: str = "fund-v1",
        max_tokens: int = 2600,
    ) -> None:
        self._resolve_backend = resolve_backend
        self._prompt_version = prompt_version
        self._max_tokens = max_tokens

    async def analyze_fund(
        self,
        context: FundOutlookContext,
        *,
        backend: str | None = None,
        model_name: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> dict[str, Any]:
        llm, model, backend_name = await self._resolve_backend(backend, model_name)
        result = await llm.structured_call(
            system=localize_system(_OUTLOOK_SYSTEM, language),
            user=build_outlook_prompt(context),
            tool_name=_OUTLOOK_TOOL,
            input_schema=fund_outlook_json_schema(),
            model=model,
            max_tokens=self._max_tokens,
        )
        analysis = FundOutlook.model_validate(result.data)
        payload = analysis.model_dump(mode="json")
        payload["disclaimer"] = RESEARCH_DISCLAIMER
        logger.info(
            "fund_outlook_completed",
            fon_kodu=context.fund.get("fon_kodu"),
            standing=payload.get("standing"),
            backend=backend_name,
        )
        return {
            "fon_kodu": context.fund.get("fon_kodu"),
            "analysis": payload,
            "backend": backend_name,
            "model": result.model_id or model,
            "prompt_version": localized_prompt_version(self._prompt_version, language),
            "snapshot_generated_at": str(context.fund.get("son_seans") or get_clock().now().isoformat()),
        }

    async def analyze_rotation(
        self,
        context: CategoryRotationContext,
        *,
        backend: str | None = None,
        model_name: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> dict[str, Any]:
        llm, model, backend_name = await self._resolve_backend(backend, model_name)
        result = await llm.structured_call(
            system=localize_system(_ROTATION_SYSTEM, language),
            user=build_rotation_prompt(context),
            tool_name=_ROTATION_TOOL,
            input_schema=category_rotation_json_schema(),
            model=model,
            max_tokens=self._max_tokens,
        )
        analysis = CategoryRotation.model_validate(result.data)
        payload = analysis.model_dump(mode="json")
        payload["disclaimer"] = RESEARCH_DISCLAIMER
        logger.info(
            "fund_rotation_completed",
            categories=len(context.categories),
            gaining=len(payload.get("gaining") or []),
            backend=backend_name,
        )
        return {
            "analysis": payload,
            "backend": backend_name,
            "model": result.model_id or model,
            "prompt_version": localized_prompt_version(f"{self._prompt_version}-rotation", language),
            "snapshot_generated_at": context.as_of or get_clock().now().isoformat(),
        }

    async def propose_allocation(
        self,
        context: CategoryRotationContext,
        *,
        goal: str,
        horizon: str,
        allowed: list[str],
        backend: str | None = None,
        model_name: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> dict[str, Any]:
        """Category weights only. Fund selection stays with the builder."""
        llm, model, backend_name = await self._resolve_backend(backend, model_name)
        result = await llm.structured_call(
            system=localize_system(_ALLOCATION_SYSTEM, language),
            user=build_allocation_prompt(context, goal=goal, horizon=horizon, allowed=allowed),
            tool_name=_ALLOCATION_TOOL,
            input_schema=allocation_proposal_json_schema(),
            model=model,
            max_tokens=self._max_tokens,
        )
        analysis = AllocationProposal.model_validate(result.data)
        payload = analysis.model_dump(mode="json")
        payload["disclaimer"] = RESEARCH_DISCLAIMER
        # Categories outside the supplied list are dropped rather than trusted:
        # the builder can only weight what has a defined role, and a stray name
        # would silently vanish there instead of being visibly refused here.
        payload["allocation"] = [a for a in payload["allocation"] if a["kategori"] in allowed]
        logger.info(
            "fund_allocation_proposed",
            goal=goal,
            horizon=horizon,
            categories=len(payload["allocation"]),
            backend=backend_name,
        )
        return {
            "analysis": payload,
            "backend": backend_name,
            "model": result.model_id or model,
            "prompt_version": localized_prompt_version(f"{self._prompt_version}-allocation", language),
            "snapshot_generated_at": context.as_of or get_clock().now().isoformat(),
        }

    async def forecast_funds(
        self,
        context: CategoryRotationContext,
        funds: list[dict[str, Any]],
        *,
        backend: str | None = None,
        model_name: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> dict[str, Any]:
        """A ranked forward view across funds. Logged and scored elsewhere."""
        llm, model, backend_name = await self._resolve_backend(backend, model_name)
        result = await llm.structured_call(
            system=localize_system(_FORECAST_SYSTEM, language),
            user=build_forecast_prompt(context, funds),
            tool_name=_FORECAST_TOOL,
            input_schema=fund_forecast_json_schema(),
            model=model,
            max_tokens=3200,
        )
        analysis = FundForecast.model_validate(result.data)
        payload = analysis.model_dump(mode="json")
        payload["disclaimer"] = RESEARCH_DISCLAIMER
        # A code the model invented, or one outside the candidate list, is
        # dropped rather than stored: a forecast on a fund that was never
        # offered cannot be scored, and would sit in the log forever unresolved.
        offered = {str(f.get("fon_kodu")) for f in funds}
        payload["candidates"] = [c for c in payload["candidates"] if c["fon_kodu"] in offered]
        payload["avoid"] = [code for code in payload["avoid"] if code in offered]
        logger.info(
            "fund_forecast_completed",
            candidates=len(payload["candidates"]),
            offered=len(offered),
            backend=backend_name,
        )
        return {
            "analysis": payload,
            "backend": backend_name,
            "model": result.model_id or model,
            "prompt_version": localized_prompt_version(f"{self._prompt_version}-forecast", language),
            "snapshot_generated_at": context.as_of or get_clock().now().isoformat(),
        }

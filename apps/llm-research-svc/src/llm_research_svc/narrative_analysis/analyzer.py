"""Synchronous, on-demand analyzer for the opportunity set.

One operator click → one structured LLM call → one server-validated verdict.
Unlike the news feature (a persisted queue + background worker feeding
calibration over time), these reads are ephemeral and fast: the whole stack is
async I/O, so awaiting a slow local model does not block the event loop, and the
gateway route carries a timeout that covers the slowest backend budget.

Two reads:

* :meth:`NarrativeAnalyzer.analyze_token` — due-diligence on one scored token.
* :meth:`NarrativeAnalyzer.analyze_market` — 'what is most logical right now'
  across the current set, with the macro regime as context.

Safety: the output schemas cannot express a trade instruction, the system prompt
forbids sizing/entries/exits, and the disclaimer is forced server-side.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from llm_research_svc.llm.base import LLMClient
from llm_research_svc.llm.language import DEFAULT_LANGUAGE, Language, localize_system, localized_prompt_version
from llm_research_svc.narrative_analysis.models import (
    RESEARCH_DISCLAIMER,
    FlowAnalysis,
    MarketAnalysis,
    NarrativeAnalysis,
    PortfolioAnalysis,
    PortfoliosAnalysis,
    RadarAnalysis,
    TokenAnalysis,
    flow_json_schema,
    market_json_schema,
    narrative_json_schema,
    portfolio_json_schema,
    portfolios_json_schema,
    radar_json_schema,
    token_json_schema,
)
from platform_observability import get_logger

logger = get_logger(__name__)

#: (client, model, backend_name) for one call. ``requested`` = per-request override.
BackendResolver = Callable[[str | None, str | None], Awaitable[tuple[LLMClient, str, str]]]

_TOKEN_TOOL = "assess_token_opportunity"
_MARKET_TOOL = "rank_current_opportunities"

_COMMON_RULES = (
    "You are a skeptical crypto research analyst assessing thematic spot opportunities.\n"
    "Rules you MUST follow:\n"
    "- This is monitoring/research interpretation ONLY. You must NOT give buy/sell "
    "instructions, position sizing, leverage, entries, exits, stop-losses or take-profits.\n"
    "- A 'verdict' is a QUALITY lean (constructive/neutral/cautious/avoid), not an order.\n"
    "- Reason only from the provided metrics; never invent prices, numbers or facts.\n"
    "- Be skeptical: token unlocks/overhang, high FDV/market-cap dilution, thin liquidity, "
    "heavy insider allocation, dead development and late-stage narratives are red flags.\n"
    "- A high momentum score is not itself bullish — it can mean a late, crowded move.\n"
    "- Express uncertainty freely; flag data_gaps when key metrics are missing.\n"
    "- Answer via the tool."
)

_TOKEN_SYSTEM = _COMMON_RULES + (
    "\nAssess ONE token as a spot opportunity. Give a balanced bull_case and bear_case, "
    "a metrics_read tying the numbers to the verdict, and honest risk_flags."
)

_MARKET_SYSTEM = _COMMON_RULES + (
    "\nAcross the tokens provided, judge which are most logical to be positioned in RIGHT NOW "
    "given the macro regime. Rank the strongest candidates (best first), name a single top_pick "
    "(or empty if none is compelling), and list any you would avoid right now. Prefer quality and "
    "durable narratives over the highest raw score."
)

# Generic no-trade base for the narrative/flow/portfolio reads (the token-specific
# unlock/FDV language in _COMMON_RULES does not apply to these views).
_NO_TRADE_RULES = (
    "You are a skeptical crypto research analyst.\n"
    "Rules you MUST follow:\n"
    "- This is monitoring/research interpretation ONLY. You must NOT give buy/sell "
    "instructions, position sizing, leverage, entries, exits, stop-losses or take-profits.\n"
    "- Reason only from the provided metrics; never invent prices, numbers or facts.\n"
    "- Be skeptical: strong momentum can be a late, crowded move rather than durable strength.\n"
    "- Express uncertainty freely; note when key metrics are missing.\n"
    "- Answer via the tool."
)

_FLOW_SYSTEM = _NO_TRADE_RULES + (
    "\nRead the current capital-flow picture: the macro regime, US spot-ETF (outside) money, and "
    "which narratives/sectors capital is rotating into vs out of. Give a 'posture' quality lean "
    "(risk_on/balanced/risk_off/mixed) — a read of conditions, not an order — and name only the "
    "rotations you actually see in the data."
)

_RADAR_SYSTEM = _NO_TRADE_RULES + (
    "\nAcross the narratives provided, judge where each sits in its lifecycle "
    "(emerging/accelerating/mature/fading) from strength, momentum, acceleration and drawdown. "
    "Rank the most compelling narratives (best first), and list which look early/emerging vs "
    "late/fading. High momentum with a large drawdown-from-peak usually means exhaustion, not strength."
)

_NARRATIVE_SYSTEM = _NO_TRADE_RULES + (
    "\nAssess ONE narrative as a theme. Judge its lifecycle stage, give a balanced set of tailwinds "
    "and headwinds, and a metrics_read tying the numbers to the stage."
)

_PORTFOLIOS_SYSTEM = _NO_TRADE_RULES + (
    "\nCompare the suggested thematic spot portfolios. Judge each template's construction "
    "(sound/balanced/concentrated/aggressive) from concentration, risk-tier mix and diversification, "
    "rank them, and name the best regime fit right now (empty if none). This is construction "
    "critique, NOT an instruction to allocate."
)

_PORTFOLIO_SYSTEM = _NO_TRADE_RULES + (
    "\nCritique ONE suggested portfolio's construction: concentration (top weight, effective breadth), "
    "risk-tier balance (how much sits in high-risk tiers) and diversification. Give a construction "
    "verdict, balanced strengths and concerns, and a construction_read. NOT an allocation instruction."
)

_FLOW_TOOL = "read_capital_flows"
_RADAR_TOOL = "rank_narratives"
_NARRATIVE_TOOL = "assess_narrative"
_PORTFOLIOS_TOOL = "compare_portfolios"
_PORTFOLIO_TOOL = "critique_portfolio"

# --- prompt rendering ------------------------------------------------------

_PCT_KEYS: tuple[tuple[str, str], ...] = (
    ("momentum_7d", "7d momentum"),
    ("momentum_30d", "30d momentum"),
    ("liquidity_ratio", "liquidity ratio (vol/mcap)"),
)


def _fmt_num(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        if abs(value) >= 1_000_000:
            return f"{value / 1_000_000:.1f}M"
        if abs(value) < 1 and value != 0:
            return f"{value:.3f}"
        return f"{value:,.2f}"
    return str(value)


def _fmt_pct(value: Any) -> str:
    return "n/a" if value is None else f"{float(value) * 100:.1f}%"


def token_facts(token: dict[str, Any]) -> str:
    """Render one scored token's feature bag into a labeled, human-readable block."""
    feats: dict[str, Any] = token.get("features") or {}
    lines = [
        f"Token: {token.get('symbol') or token.get('id')} ({token.get('name') or 'unknown'})",
        f"Composite score: {_fmt_num(token.get('score'))} | Risk tier: {token.get('risk_tier', 'n/a')}",
        f"Market cap: {_fmt_num(token.get('market_cap'))} | Price: {_fmt_num(token.get('price'))}",
    ]
    for key, label in _PCT_KEYS:
        if key in feats:
            lines.append(f"{label}: {_fmt_pct(feats.get(key))}")
    fdv = feats.get("fdv_mcap_ratio")
    if fdv is not None:
        lines.append(f"FDV/market-cap: {_fmt_num(fdv)}x (higher = more locked supply / dilution)")
    unlock = feats.get("unlock_risk")
    insider = feats.get("insider_allocation_pct")
    if unlock is not None or insider is not None:
        lines.append(
            f"Unlock risk: {_fmt_num(unlock)} (0-1) | Insider allocation: {_fmt_num(insider)}% (team/investors)"
        )
    smart = feats.get("smart_money_net_inflow")
    if smart is not None:
        lines.append(
            f"Smart-money 7d net DEX flow: {_fmt_num(smart)} USD "
            f"({_fmt_num(feats.get('smart_money_wallets'))} wallets accumulating)"
        )
    dev_commits = feats.get("dev_commits_4w")
    if dev_commits is not None or feats.get("dev_stars") is not None:
        lines.append(f"Dev: {_fmt_num(dev_commits)} commits/4w | {_fmt_num(feats.get('dev_stars'))} stars")
    backers = token.get("vc_backers") or []
    if backers:
        raised = feats.get("vc_total_raised")
        lines.append(f"Backers: {', '.join(backers[:5])} | raised {_fmt_num(raised)} USD")
    listing = feats.get("listing_breadth")
    if listing is not None:
        lines.append(f"Listed pairs: {_fmt_num(listing)}")
    return "\n".join(lines)


def _token_row(token: dict[str, Any]) -> str:
    feats: dict[str, Any] = token.get("features") or {}
    return (
        f"- {token.get('symbol') or token.get('id')}: score {_fmt_num(token.get('score'))}, "
        f"tier {token.get('risk_tier', '?')}, 7d {_fmt_pct(feats.get('momentum_7d'))}, "
        f"FDV/MC {_fmt_num(feats.get('fdv_mcap_ratio'))}x, unlock {_fmt_num(feats.get('unlock_risk'))}, "
        f"insider {_fmt_num(feats.get('insider_allocation_pct'))}%, "
        f"smart$ {_fmt_num(feats.get('smart_money_net_inflow'))}, mcap {_fmt_num(token.get('market_cap'))}"
    )


def regime_line(capital_flows: dict[str, Any] | None) -> str:
    """One-line macro read from the capital_flows snapshot (best-effort)."""
    if not capital_flows:
        return "Macro regime: unavailable."
    regime = capital_flows.get("regime") or {}
    stablecoin = regime.get("stablecoin") or {}
    return (
        f"Macro regime: {regime.get('risk_state', 'unknown')} | "
        f"BTC dominance {_fmt_num(regime.get('btc_dominance'))}% | "
        f"stablecoin supply {stablecoin.get('direction', 'unknown')}."
    )


def build_market_prompt(tokens: list[dict[str, Any]], capital_flows: dict[str, Any] | None) -> str:
    rows = "\n".join(_token_row(t) for t in tokens)
    return (
        f"{regime_line(capital_flows)}\n\n"
        f"CURRENT SCORED OPPORTUNITIES (narrative-svc, best score first):\n{rows}\n\n"
        "Judge which of these are most logical to hold RIGHT NOW given the regime."
    )


def _as_float(value: Any) -> float:
    """Best-effort float for sorting/aggregation (None/garbage -> 0.0)."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


# --- Capital Flows prompt --------------------------------------------------


def _etf_line(etf: dict[str, Any]) -> str:
    return (
        f"- {etf.get('id')}: latest net {_fmt_num(etf.get('latest_net_inflow'))} USD "
        f"({etf.get('direction', '?')}), {_fmt_num(etf.get('window_days'))}d sum "
        f"{_fmt_num(etf.get('window_net_inflow'))} USD"
    )


def _flow_row(row: dict[str, Any]) -> str:
    return (
        f"- {row.get('name') or row.get('id')}: {row.get('direction', '?')}, "
        f"rotation {_fmt_num(row.get('rotation_score'))}, net flow {_fmt_num(row.get('mcap_flow_usd'))} USD, "
        f"mcap share {_fmt_pct(row.get('mcap_share'))} ({_fmt_pct(row.get('mcap_share_change'))} chg)"
    )


def flow_facts(capital_flows: dict[str, Any]) -> str:
    """Render the capital_flows snapshot into a labeled, human-readable block."""
    regime = capital_flows.get("regime") or {}
    stable = regime.get("stablecoin") or {}
    mom = regime.get("total_mcap_momentum") or {}
    lines = [
        "MACRO REGIME:",
        f"- Risk state: {regime.get('risk_state', 'unknown')}",
        f"- Total market cap: {_fmt_num(regime.get('total_market_cap'))} (30d {_fmt_pct(mom.get('30d'))})",
        f"- BTC dominance: {_fmt_num(regime.get('btc_dominance'))}%",
        f"- Stablecoin supply: {_fmt_num(stable.get('supply'))} ({stable.get('direction', 'unknown')})",
    ]
    etfs = capital_flows.get("etf_flows") or []
    if etfs:
        lines.append("\nUS SPOT ETF FLOWS (outside money):")
        lines.extend(_etf_line(e) for e in etfs)
    narratives = capital_flows.get("narratives") or []
    if narratives:
        ranked = sorted(narratives, key=lambda r: abs(_as_float(r.get("rotation_score"))), reverse=True)
        lines.append("\nNARRATIVE ROTATION (largest moves first):")
        lines.extend(_flow_row(r) for r in ranked[:12])
    return "\n".join(lines)


# --- Narrative Radar prompt ------------------------------------------------


def narrative_row(n: dict[str, Any]) -> str:
    return (
        f"- {n.get('name') or n.get('id')}: stage {n.get('lifecycle', '?')}, "
        f"strength {_fmt_num(n.get('strength'))}, mom24h {_fmt_pct(n.get('momentum'))}, "
        f"accel {_fmt_pct(n.get('acceleration'))}, dd-from-peak {_fmt_pct(n.get('drawdown_from_peak'))}, "
        f"TVL {_fmt_num(n.get('tvl'))}, mcap {_fmt_num(n.get('market_cap'))}"
    )


def build_radar_prompt(narratives: list[dict[str, Any]]) -> str:
    rows = "\n".join(narrative_row(n) for n in narratives)
    return (
        f"CURRENT NARRATIVES (narrative-svc):\n{rows}\n\n"
        "Judge where each narrative sits in its lifecycle and which are most compelling right now."
    )


def narrative_facts(n: dict[str, Any]) -> str:
    """Render one narrative's metrics into a labeled block for the single-narrative read."""
    return "\n".join(
        [
            f"Narrative: {n.get('name') or n.get('id')}",
            f"Lifecycle stage (narrative-svc): {n.get('lifecycle', 'n/a')}",
            f"Strength: {_fmt_num(n.get('strength'))} (0-1) | 24h momentum: {_fmt_pct(n.get('momentum'))}",
            f"Acceleration: {_fmt_pct(n.get('acceleration'))} | Drawdown from peak: {_fmt_pct(n.get('drawdown_from_peak'))}",
            f"Market cap: {_fmt_num(n.get('market_cap'))} | 24h volume: {_fmt_num(n.get('volume_24h'))} "
            f"| TVL: {_fmt_num(n.get('tvl'))}",
        ]
    )


# --- Suggested Portfolios prompt -------------------------------------------


def _portfolio_summary(book: dict[str, Any]) -> dict[str, Any]:
    positions = book.get("positions") or []
    weights = [_as_float(p.get("weight")) for p in positions]
    tiers: dict[str, int] = {}
    core = 0
    for p in positions:
        tier = str(p.get("risk_tier") or "n/a")
        tiers[tier] = tiers.get(tier, 0) + 1
        if p.get("kind") == "core":
            core += 1
    return {
        "n": len(positions),
        "top": max(weights) if weights else 0.0,
        "tiers": tiers,
        "core": core,
        "invested": _as_float(book.get("invested")),
    }


def _tier_mix(tiers: dict[str, int]) -> str:
    return ", ".join(f"{k} {v}" for k, v in sorted(tiers.items())) or "n/a"


def portfolio_facts(name: str, book: dict[str, Any]) -> str:
    """Render one suggested portfolio (with a computed concentration summary)."""
    s = _portfolio_summary(book)
    lines = [
        f"Portfolio template: {name}",
        f"Invested: {_fmt_pct(s['invested'])} | Positions: {s['n']} (core {s['core']}) "
        f"| Top weight: {_fmt_pct(s['top'])}",
        f"Risk-tier mix: {_tier_mix(s['tiers'])}",
        "Holdings:",
    ]
    for p in book.get("positions") or []:
        lines.append(
            f"- {p.get('symbol') or p.get('token_id')}: weight {_fmt_pct(p.get('weight'))}, "
            f"{p.get('kind', '?')}, tier {p.get('risk_tier', '?')}, score {_fmt_num(p.get('score'))}"
        )
    return "\n".join(lines)


def _portfolio_line(name: str, book: dict[str, Any]) -> str:
    s = _portfolio_summary(book)
    return (
        f"- {name}: invested {_fmt_pct(s['invested'])}, {s['n']} positions (core {s['core']}), "
        f"top weight {_fmt_pct(s['top'])}, tiers [{_tier_mix(s['tiers'])}]"
    )


def build_portfolios_prompt(portfolios: dict[str, dict[str, Any]]) -> str:
    rows = "\n".join(_portfolio_line(name, book) for name, book in portfolios.items())
    return (
        f"SUGGESTED THEMATIC PORTFOLIOS (narrative-svc):\n{rows}\n\n"
        "Compare their construction and judge which template best fits the current regime."
    )


# --- analyzer --------------------------------------------------------------


class NarrativeAnalyzer:
    """Runs one structured LLM analysis per operator request (no persistence)."""

    def __init__(
        self,
        *,
        resolve_backend: BackendResolver,
        prompt_version: str = "narrative-v1",
        max_tokens: int = 1200,
    ) -> None:
        self._resolve_backend = resolve_backend
        self._prompt_version = prompt_version
        self._max_tokens = max_tokens

    @property
    def prompt_version(self) -> str:
        return self._prompt_version

    async def analyze_token(
        self,
        token: dict[str, Any],
        *,
        requested_backend: str | None = None,
        model_name: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> tuple[TokenAnalysis, dict[str, str]]:
        llm, model, backend = await self._resolve_backend(requested_backend, model_name)
        result = await llm.structured_call(
            system=localize_system(_TOKEN_SYSTEM, language),
            user=token_facts(token),
            tool_name=_TOKEN_TOOL,
            input_schema=token_json_schema(),
            model=model,
            max_tokens=self._max_tokens,
        )
        analysis = TokenAnalysis.model_validate(result.data).model_copy(update={"disclaimer": RESEARCH_DISCLAIMER})
        meta = self._meta(backend, result, model, language)
        logger.info(
            "narrative_token_analyzed",
            token=token.get("symbol") or token.get("id"),
            verdict=analysis.verdict.value,
            backend=backend,
        )
        return analysis, meta

    async def analyze_market(
        self,
        tokens: list[dict[str, Any]],
        capital_flows: dict[str, Any] | None,
        *,
        requested_backend: str | None = None,
        model_name: str | None = None,
        min_ranked: int = 3,
        language: Language = DEFAULT_LANGUAGE,
    ) -> tuple[MarketAnalysis, dict[str, str]]:
        llm, model, backend = await self._resolve_backend(requested_backend, model_name)
        wanted = min(min_ranked, len(tokens)) if tokens else 0
        result = await llm.structured_call(
            system=localize_system(_MARKET_SYSTEM, language),
            user=build_market_prompt(tokens, capital_flows),
            tool_name=_MARKET_TOOL,
            input_schema=market_json_schema(min_ranked=wanted),
            model=model,
            max_tokens=self._max_tokens,
        )
        analysis = MarketAnalysis.model_validate(result.data).model_copy(update={"disclaimer": RESEARCH_DISCLAIMER})
        meta = self._meta(backend, result, model, language)
        logger.info(
            "narrative_market_analyzed",
            ranked=len(analysis.ranking),
            top_pick=analysis.top_pick,
            backend=backend,
        )
        return analysis, meta

    def _meta(self, backend: str, result: Any, model: str, language: Language) -> dict[str, str]:
        return {
            "backend": backend,
            "model": result.model_id or model,
            "prompt_version": localized_prompt_version(self._prompt_version, language),
        }

    async def analyze_flows(
        self,
        capital_flows: dict[str, Any],
        *,
        requested_backend: str | None = None,
        model_name: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> tuple[FlowAnalysis, dict[str, str]]:
        llm, model, backend = await self._resolve_backend(requested_backend, model_name)
        result = await llm.structured_call(
            system=localize_system(_FLOW_SYSTEM, language),
            user=flow_facts(capital_flows),
            tool_name=_FLOW_TOOL,
            input_schema=flow_json_schema(),
            model=model,
            max_tokens=self._max_tokens,
        )
        analysis = FlowAnalysis.model_validate(result.data).model_copy(update={"disclaimer": RESEARCH_DISCLAIMER})
        meta = self._meta(backend, result, model, language)
        logger.info("narrative_flows_analyzed", posture=analysis.posture.value, backend=backend)
        return analysis, meta

    async def analyze_radar(
        self,
        narratives: list[dict[str, Any]],
        *,
        requested_backend: str | None = None,
        model_name: str | None = None,
        min_ranked: int = 3,
        language: Language = DEFAULT_LANGUAGE,
    ) -> tuple[RadarAnalysis, dict[str, str]]:
        llm, model, backend = await self._resolve_backend(requested_backend, model_name)
        wanted = min(min_ranked, len(narratives)) if narratives else 0
        result = await llm.structured_call(
            system=localize_system(_RADAR_SYSTEM, language),
            user=build_radar_prompt(narratives),
            tool_name=_RADAR_TOOL,
            input_schema=radar_json_schema(min_ranked=wanted),
            model=model,
            max_tokens=self._max_tokens,
        )
        analysis = RadarAnalysis.model_validate(result.data).model_copy(update={"disclaimer": RESEARCH_DISCLAIMER})
        meta = self._meta(backend, result, model, language)
        logger.info("narrative_radar_analyzed", ranked=len(analysis.ranking), backend=backend)
        return analysis, meta

    async def analyze_narrative(
        self,
        narrative: dict[str, Any],
        *,
        requested_backend: str | None = None,
        model_name: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> tuple[NarrativeAnalysis, dict[str, str]]:
        llm, model, backend = await self._resolve_backend(requested_backend, model_name)
        result = await llm.structured_call(
            system=localize_system(_NARRATIVE_SYSTEM, language),
            user=narrative_facts(narrative),
            tool_name=_NARRATIVE_TOOL,
            input_schema=narrative_json_schema(),
            model=model,
            max_tokens=self._max_tokens,
        )
        analysis = NarrativeAnalysis.model_validate(result.data).model_copy(update={"disclaimer": RESEARCH_DISCLAIMER})
        meta = self._meta(backend, result, model, language)
        logger.info(
            "narrative_analyzed",
            narrative=narrative.get("name") or narrative.get("id"),
            stage=analysis.stage.value,
            backend=backend,
        )
        return analysis, meta

    async def analyze_portfolios(
        self,
        portfolios: dict[str, dict[str, Any]],
        *,
        requested_backend: str | None = None,
        model_name: str | None = None,
        min_ranked: int = 2,
        language: Language = DEFAULT_LANGUAGE,
    ) -> tuple[PortfoliosAnalysis, dict[str, str]]:
        llm, model, backend = await self._resolve_backend(requested_backend, model_name)
        wanted = min(min_ranked, len(portfolios)) if portfolios else 0
        result = await llm.structured_call(
            system=localize_system(_PORTFOLIOS_SYSTEM, language),
            user=build_portfolios_prompt(portfolios),
            tool_name=_PORTFOLIOS_TOOL,
            input_schema=portfolios_json_schema(min_ranked=wanted),
            model=model,
            max_tokens=self._max_tokens,
        )
        analysis = PortfoliosAnalysis.model_validate(result.data).model_copy(update={"disclaimer": RESEARCH_DISCLAIMER})
        meta = self._meta(backend, result, model, language)
        logger.info(
            "narrative_portfolios_analyzed", ranked=len(analysis.ranking), best_fit=analysis.best_fit, backend=backend
        )
        return analysis, meta

    async def analyze_portfolio(
        self,
        name: str,
        book: dict[str, Any],
        *,
        requested_backend: str | None = None,
        model_name: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> tuple[PortfolioAnalysis, dict[str, str]]:
        llm, model, backend = await self._resolve_backend(requested_backend, model_name)
        result = await llm.structured_call(
            system=localize_system(_PORTFOLIO_SYSTEM, language),
            user=portfolio_facts(name, book),
            tool_name=_PORTFOLIO_TOOL,
            input_schema=portfolio_json_schema(),
            model=model,
            max_tokens=self._max_tokens,
        )
        analysis = PortfolioAnalysis.model_validate(result.data).model_copy(update={"disclaimer": RESEARCH_DISCLAIMER})
        meta = self._meta(backend, result, model, language)
        logger.info("narrative_portfolio_analyzed", template=name, verdict=analysis.verdict.value, backend=backend)
        return analysis, meta

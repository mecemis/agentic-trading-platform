"""Build suggested portfolios from scored token candidates.

Pure + deterministic. Per template: a fixed core, then the top-scored candidates
in the allowed risk tiers, weighted by score within the satellite budget and
capped per token. When few candidates pass (caps bind), the portfolio simply
holds less than fully invested — it never over-concentrates. Advisory only.
"""

from __future__ import annotations

from datetime import datetime

from narrative_svc.portfolio.model import Portfolio, PortfolioTemplate, Position
from narrative_svc.portfolio.templates import TEMPLATES
from narrative_svc.scoring.model import DEFAULT_UNLOCK
from narrative_svc.scoring.scorer import TokenScoreSnapshot


def _effective_score(c: TokenScoreSnapshot) -> float:
    """Score discounted by unlock overhang — a token that scores well but has a
    heavy/imminent unlock is worth less in the book than its raw score implies."""
    return c.score * (1.0 - c.unlock_risk)


def build_portfolio(candidates: list[TokenScoreSnapshot], template: PortfolioTemplate, as_of: datetime) -> Portfolio:
    by_id = {c.token_id: c for c in candidates}
    total_core = sum(template.core.values())
    satellite_budget = max(0.0, 1.0 - total_core)

    positions: list[Position] = []
    for core_id, core_weight in template.core.items():
        cand = by_id.get(core_id)
        core_symbol = cand.symbol if cand else None
        positions.append(Position(token_id=core_id, symbol=core_symbol, weight=round(core_weight, 4), kind="core"))

    # Severe unlock overhang is excluded outright; the rest are ranked and weighted
    # by unlock-discounted score, so an imminent/heavy unlock both lowers the chance
    # of selection and shrinks the weight if selected.
    pool = [
        c
        for c in candidates
        if c.risk_tier in template.allowed_risk_tiers
        and c.token_id not in template.core
        and c.unlock_risk < DEFAULT_UNLOCK.severe
    ]
    pool.sort(key=_effective_score, reverse=True)
    chosen = pool[: template.max_positions]
    total_eff = sum(_effective_score(c) for c in chosen)
    for cand in chosen:
        raw = satellite_budget * (_effective_score(cand) / total_eff) if total_eff > 0 else 0.0
        weight = min(raw, template.max_weight_per_token)
        if weight > 0:
            positions.append(
                Position(
                    token_id=cand.token_id,
                    symbol=cand.symbol,
                    weight=round(weight, 4),
                    kind="satellite",
                    risk_tier=cand.risk_tier.value,
                    score=round(cand.score, 4),
                )
            )

    return Portfolio(template=template.name, positions=positions, as_of=as_of)


def build_portfolios(candidates: list[TokenScoreSnapshot], as_of: datetime) -> dict[str, Portfolio]:
    return {template.name: build_portfolio(candidates, template, as_of) for template in TEMPLATES}

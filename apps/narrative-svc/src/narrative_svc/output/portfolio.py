"""Portfolio view -- dashboard-ready JSON for the suggested portfolios."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from narrative_svc.portfolio.model import Portfolio


def portfolio_to_dict(portfolio: Portfolio) -> dict[str, Any]:
    return {
        "template": portfolio.template,
        "as_of": portfolio.as_of.isoformat(),
        "invested": round(sum(p.weight for p in portfolio.positions), 4),
        "positions": [
            {
                "token_id": p.token_id,
                "symbol": p.symbol,
                "weight": p.weight,
                "kind": p.kind,
                "risk_tier": p.risk_tier,
                "score": p.score,
            }
            for p in portfolio.positions
        ],
    }


def build_portfolios_view(portfolios: dict[str, Portfolio], *, generated_at: datetime) -> dict[str, Any]:
    return {
        "generated_at": generated_at.isoformat(),
        "portfolios": {name: portfolio_to_dict(p) for name, p in portfolios.items()},
    }

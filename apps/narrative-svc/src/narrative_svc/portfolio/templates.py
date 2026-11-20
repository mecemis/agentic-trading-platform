"""The three suggested-portfolio templates (calibrated to a small, liquid book).

Conservative = big BTC/ETH core + a few low-risk satellites. Aggressive = small
core + more satellites across all risk tiers. Versioned, deterministic.
"""

from __future__ import annotations

from narrative_svc.portfolio.model import PortfolioTemplate
from narrative_svc.scoring.model import RiskTier

CONSERVATIVE = PortfolioTemplate(
    name="conservative",
    core={"bitcoin": 0.40, "ethereum": 0.30},  # 70% core
    max_positions=6,
    max_weight_per_token=0.08,
    allowed_risk_tiers=frozenset({RiskTier.LOW}),
)

BALANCED = PortfolioTemplate(
    name="balanced",
    core={"bitcoin": 0.25, "ethereum": 0.20},  # 45% core
    max_positions=12,
    max_weight_per_token=0.06,
    allowed_risk_tiers=frozenset({RiskTier.LOW, RiskTier.MEDIUM}),
)

AGGRESSIVE = PortfolioTemplate(
    name="aggressive",
    core={"bitcoin": 0.15, "ethereum": 0.10},  # 25% core
    max_positions=18,
    max_weight_per_token=0.05,
    allowed_risk_tiers=frozenset({RiskTier.LOW, RiskTier.MEDIUM, RiskTier.HIGH}),
)

TEMPLATES = (CONSERVATIVE, BALANCED, AGGRESSIVE)

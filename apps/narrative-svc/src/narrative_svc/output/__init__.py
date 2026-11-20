"""Dashboard-ready output builders."""

from narrative_svc.output.dashboard import build_narrative_radar
from narrative_svc.output.flows import build_capital_flows
from narrative_svc.output.opportunities import build_opportunities
from narrative_svc.output.portfolio import build_portfolios_view

__all__ = ["build_capital_flows", "build_narrative_radar", "build_opportunities", "build_portfolios_view"]

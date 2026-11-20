"""On-demand AI analysis of one trading pair's chart context.

Operator tooling: an analysis exists only because someone clicked
"AI analyze" on the dashboard's Markets chart. Read-only and advisory —
it gathers multi-timeframe price facts from ``market_data.candles``, the
same computed S/R levels the chart shows (market-data-svc
``/api/v1/levels``), and recent per-asset news from the news store, runs
one structured LLM call, and returns a schema-validated directional read
with key levels and watch zones. It never trades, never writes market
state, and the output schema cannot express a trade instruction by
construction (no sizes, entries, exits, stops or leverage).
"""

from __future__ import annotations

from llm_research_svc.market_analysis.api import (
    MarketAnalysisContext,
    init_market_analysis_api,
    router,
)

__all__ = ["MarketAnalysisContext", "init_market_analysis_api", "router"]

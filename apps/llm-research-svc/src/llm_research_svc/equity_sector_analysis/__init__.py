"""AI reads over the measured US-equity sector board.

Two analyses: which sectors gain importance (over a tactical and a thematic
horizon, because they disagree), and which companies inside one sector carry
potential. Both reason against market-data-svc's measurements rather than
restating them, and neither schema can express a trade or a price target.
"""

from llm_research_svc.equity_sector_analysis.api import (
    EquitySectorAnalysisContext,
    init_equity_sector_analysis_api,
)
from llm_research_svc.equity_sector_analysis.api import router as equity_sector_analysis_router

__all__ = [
    "EquitySectorAnalysisContext",
    "equity_sector_analysis_router",
    "init_equity_sector_analysis_api",
]

"""On-demand AI reads over the measured TEFAS fund lane.

Research tooling, off the capital path. The schemas cannot express a trade, and
the one rule specific to this lane is enforced by the contract rather than the
prompt: past return is not an available basis for a judgement, because it was
measured over five years and does not persist.
"""

from llm_research_svc.fund_analysis.analyzer import FundAnalyzer
from llm_research_svc.fund_analysis.api import FundAnalysisContext, init_fund_analysis_api
from llm_research_svc.fund_analysis.api import router as fund_analysis_router
from llm_research_svc.fund_analysis.context import FundContextBuilder, FundContextError
from llm_research_svc.fund_analysis.wiring import build_fund_analysis

__all__ = [
    "FundAnalysisContext",
    "FundAnalyzer",
    "FundContextBuilder",
    "FundContextError",
    "build_fund_analysis",
    "fund_analysis_router",
    "init_fund_analysis_api",
]

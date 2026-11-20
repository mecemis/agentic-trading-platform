"""On-demand AI analysis of the narrative-svc opportunity set.

Operator tooling: an analysis exists only because someone clicked "AI analiz" in
the dashboard's Narrative Intel → Opportunities view. Read-only and advisory —
it reads the latest materialized ``opportunities`` snapshot (plus the
``capital_flows`` macro read for context) that narrative-svc already writes to
``narrative.dashboard_snapshots``, runs one structured LLM call, and returns a
schema-validated verdict. It never trades, never writes narrative state, and the
output schema cannot express a trade instruction by construction.
"""

from __future__ import annotations

from llm_research_svc.narrative_analysis.api import (
    NarrativeAnalysisContext,
    init_narrative_analysis_api,
    router,
)

__all__ = ["NarrativeAnalysisContext", "init_narrative_analysis_api", "router"]

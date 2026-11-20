"""Domain models for the news feature.

Flow:  source → ``NewsItemDraft`` → store (dedup) → ``AssetMapping`` rows →
       optional body extraction → operator-requested ``NewsAiAnalysis``.

``NewsAiAnalysis`` is the strict, server-validated contract for LLM output.
It deliberately has **no** fields that could express a trade instruction
(no entries/exits/sizes/stops), and the disclaimer is overwritten server-side
after validation — a mis-behaving model cannot remove it.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

RESEARCH_DISCLAIMER = "Research interpretation only; not financial advice or an executable trading signal."


def canonical_dedup_key(url: str) -> str:
    """Stable article identity: hash of the canonicalized article URL."""
    canonical = url.strip().rstrip("/").lower()
    # Strip common tracking query params without losing meaningful queries.
    if "?" in canonical:
        base, _, query = canonical.partition("?")
        kept = [p for p in query.split("&") if p and not p.startswith(("utm_", "ref=", "src=", "fbclid", "gclid"))]
        canonical = base + ("?" + "&".join(sorted(kept)) if kept else "")
    return hashlib.sha256(canonical.encode()).hexdigest()[:32]


class PublishedAtPrecision(StrEnum):
    """How precisely the source stated the publication time."""

    MINUTE = "minute"
    DAY = "day"
    UNKNOWN = "unknown"


class ContentStatus(StrEnum):
    """Lifecycle of the article-body extraction attempt."""

    PENDING = "pending"
    EXTRACTED = "extracted"
    SKIPPED_ROBOTS = "skipped_robots"
    SKIPPED_PAYWALL = "skipped_paywall"
    FAILED = "failed"
    TOO_LARGE = "too_large"
    UNSUPPORTED = "unsupported"


class Relevance(StrEnum):
    """How an article relates to a mapped asset."""

    DIRECT = "direct"
    INDIRECT = "indirect"
    BROAD_MARKET = "broad_market"


class MatchSource(StrEnum):
    """Provenance of an asset mapping (for auditability + ambiguity review)."""

    FINVIZ_TAG = "finviz_tag"
    ALIAS_TITLE = "alias_title"
    ALIAS_BODY = "alias_body"
    ECOSYSTEM = "ecosystem"
    MARKET_WIDE = "market_wide"


class AnalysisStatus(StrEnum):
    """Lifecycle of an operator-requested AI analysis."""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class FeedbackVerdict(StrEnum):
    """Operator judgement on a mapping edge or an analysis' direction."""

    CORRECT = "correct"
    INCORRECT = "incorrect"


@dataclass(frozen=True, slots=True)
class NewsItemDraft:
    """A normalized article candidate from any news index source."""

    title: str
    canonical_url: str
    publisher: str
    published_at: datetime
    published_at_precision: PublishedAtPrecision
    source: str
    source_url: str = ""
    raw_tags: list[str] = field(default_factory=list)
    # Source-provided teaser/summary (e.g. RSS <description>). Stored as the
    # initial body; full-page extraction upgrades it when permitted.
    summary: str = ""

    @property
    def dedup_key(self) -> str:
        return canonical_dedup_key(self.canonical_url)


@dataclass(frozen=True, slots=True)
class AssetMapping:
    """One article → asset relevance edge."""

    asset: str
    symbol: str | None
    relevance: Relevance
    match_source: MatchSource
    matched_alias: str = ""
    confidence: float = 1.0


class AnalysisDirection(StrEnum):
    """Directional bias vocabulary for the AI analysis (advisory only)."""

    STRONGLY_BULLISH = "strongly_bullish"
    BULLISH = "bullish"
    NEUTRAL = "neutral"
    BEARISH = "bearish"
    STRONGLY_BEARISH = "strongly_bearish"
    UNCERTAIN = "uncertain"


class ImpactHorizon(StrEnum):
    """Expected time horizon of the estimated impact."""

    IMMEDIATE = "immediate"
    INTRADAY = "intraday"
    DAYS_1_3 = "days_1_3"
    WEEKS_1_2 = "weeks_1_2"
    LONGER_TERM = "longer_term"


class ExpectedVolatility(StrEnum):
    """Expected volatility contribution of the event."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    EXTREME = "extreme"


class AnalysisRiskFlag(StrEnum):
    """Caveats the model (or server) attaches to an analysis."""

    RUMOR = "rumor"
    OPINION = "opinion"
    OLD_NEWS = "old_news"
    ALREADY_PRICED_IN = "already_priced_in"
    AMBIGUOUS_MAPPING = "ambiguous_mapping"
    SOURCE_RELIABILITY = "source_reliability"
    HEADLINE_ONLY = "headline_only"
    CLICKBAIT = "clickbait"


class AssetImpact(BaseModel):
    """Estimated impact of the article on one asset. Advisory, never executive."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: str = Field(min_length=1, description="Base asset, e.g. 'BTC'.")
    relationship: Relevance
    direction: AnalysisDirection
    confidence: float = Field(ge=0.0, le=1.0)
    impact_horizon: ImpactHorizon
    expected_volatility: ExpectedVolatility
    reasoning: str = Field(min_length=1)
    supporting_evidence: list[str] = Field(default_factory=list)
    counterarguments: list[str] = Field(default_factory=list)
    invalidation_conditions: list[str] = Field(default_factory=list)


class NewsAiAnalysis(BaseModel):
    """Validated structured output of one manual news analysis.

    ``extra="forbid"`` + enum-typed fields make this the server-side guard the
    LLM output must pass before persistence. The schema cannot express trade
    instructions by construction.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    summary: str = Field(min_length=1)
    article_facts: list[str] = Field(default_factory=list)
    primary_assets: list[AssetImpact] = Field(default_factory=list)
    risk_flags: list[AnalysisRiskFlag] = Field(default_factory=list)
    disclaimer: str = RESEARCH_DISCLAIMER

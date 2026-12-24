"""Synchronous multi-article news synthesis for one base asset.

One operator click → one structured LLM call over the recent headline set
(plus the per-article AI analyses that already completed) → one combined,
server-validated directional read. Mirrors the market-analysis feature:
ephemeral (no queue, no persistence — a re-click regenerates), async end to
end, and the gateway route carries the timeout that covers the slowest
backend budget.

Safety: the output schema cannot express a trade instruction, the system
prompt forbids sizing/entries/exits, and the disclaimer is forced
server-side.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from platform_llm.base import LLMClient
from platform_llm.language import DEFAULT_LANGUAGE, Language, localize_system, localized_prompt_version
from pydantic import BaseModel, ConfigDict, Field

from llm_research_svc.news.models import RESEARCH_DISCLAIMER, AnalysisDirection
from platform_observability import get_logger

logger = get_logger(__name__)

#: (client, model, backend_name) for one call. ``requested`` = per-request override.
BackendResolver = Callable[[str | None, str | None], Awaitable[tuple[LLMClient, str, str]]]

_SYNTHESIS_TOOL = "synthesize_asset_news"

_SYNTHESIS_SYSTEM = (
    "You are a skeptical crypto news analyst synthesizing the recent news flow for ONE asset.\n"
    "Rules you MUST follow:\n"
    "- This is monitoring/research interpretation ONLY. You must NOT give buy/sell "
    "instructions, position sizing, leverage, entries, exits, stop-losses or take-profits.\n"
    "- 'direction' is the combined news-flow LEAN for the asset with a confidence — not an order. "
    "'uncertain' is a valid answer when the flow is thin or contradictory.\n"
    "- Reason only from the provided headlines and per-article reads; never invent events, "
    "numbers or facts.\n"
    "- Weigh the SET, not each item equally: judge relevance to the asset, prefer primary/direct "
    "items over broad-market noise, and treat near-duplicate headlines (same cluster) as ONE story.\n"
    "- Be skeptical: old news, rumors, opinion pieces and stories the market already moved on are "
    "weak evidence — list what you discounted and why in 'discounted'.\n"
    "- Where per-article AI reads are provided, treat them as prior assessments to aggregate and "
    "challenge, not ground truth.\n"
    "- Answer via the tool."
)


class NewsSynthesis(BaseModel):
    """Validated structured output of one multi-article synthesis."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    summary: str = Field(min_length=1, description="2-4 sentence combined read of the recent news flow.")
    direction: AnalysisDirection
    confidence: float = Field(ge=0.0, le=1.0)
    key_drivers: list[str] = Field(default_factory=list, description="The stories/themes that drive the lean.")
    risk_events: list[str] = Field(
        default_factory=list, description="Upcoming or unresolved events that could flip it."
    )
    discounted: list[str] = Field(default_factory=list, description="Items judged stale/priced-in/rumor and why.")
    disclaimer: str = RESEARCH_DISCLAIMER


def _require_min_items(schema: dict[str, Any], field: str, minimum: int) -> None:
    """Mark ``field`` required with ``minItems`` (schema-constrained backends obey
    this where prompt instructions alone don't — small local models default to
    the lazy empty list). Same guard as the news/narrative/market features."""
    if minimum <= 0:
        return
    required = list(schema.get("required", []))
    if field not in required:
        required.append(field)
    schema["required"] = required
    schema["properties"][field]["minItems"] = minimum


def synthesis_json_schema() -> dict[str, Any]:
    """Strict JSON schema for the synthesis structured call.

    Forces at least one key driver so the model grounds its lean in an
    actual story instead of returning a direction with empty evidence.
    """
    schema = NewsSynthesis.model_json_schema()
    schema.pop("title", None)
    _require_min_items(schema, "key_drivers", 1)
    return schema


def _age(published_at: Any, now: datetime) -> str:
    if not isinstance(published_at, datetime):
        return "?"
    hours = max(0.0, (now - published_at).total_seconds() / 3600.0)
    if hours < 1.0:
        return f"{int(hours * 60)}m ago"
    if hours < 48.0:
        return f"{hours:.0f}h ago"
    return f"{hours / 24.0:.1f}d ago"


def _headline_lines(articles: list[dict[str, Any]], *, now: datetime) -> list[str]:
    lines: list[str] = []
    seen_clusters: set[str] = set()
    for article in articles:
        cluster = str(article.get("cluster_id") or article.get("article_id"))
        suffix = ""
        if cluster in seen_clusters:
            continue  # same story from another feed — one line per cluster
        seen_clusters.add(cluster)
        size = article.get("cluster_size") or 1
        if isinstance(size, int) and size > 1:
            suffix = f" [reported by {size} sources]"
        relevance = article.get("relevance") or "broad_market"
        lines.append(
            f"- [{_age(article.get('published_at'), now)}] ({relevance}, {article.get('publisher')}) "
            f"{article.get('title')}{suffix}"
        )
    return lines


def _impact_lines(completed: list[dict[str, Any]], *, asset: str) -> list[str]:
    """Per-article AI reads for this asset, from the completed analyses' results."""
    lines: list[str] = []
    for row in completed:
        result = row.get("result") or {}
        for impact in result.get("primary_assets", []):
            if str(impact.get("symbol", "")).upper() != asset.upper():
                continue
            lines.append(
                f'- "{row.get("title")}" → {impact.get("direction")} '
                f"(confidence {impact.get('confidence')}, horizon {impact.get('impact_horizon')}): "
                f"{impact.get('reasoning')}"
            )
            break
    return lines


def build_synthesis_prompt(
    *,
    asset: str,
    articles: list[dict[str, Any]],
    completed: list[dict[str, Any]],
    window_hours: int,
    now: datetime,
) -> str:
    """Render the article set (+ prior per-article reads) into one labeled block."""
    headlines = _headline_lines(articles, now=now)
    impacts = _impact_lines(completed, asset=asset)
    impact_block = (
        "PRIOR PER-ARTICLE AI READS for this asset (aggregate and challenge):\n" + "\n".join(impacts)
        if impacts
        else "PRIOR PER-ARTICLE AI READS: none completed yet."
    )
    return (
        f"ASSET: {asset} (as of {now.isoformat()})\n"
        f"NEWS WINDOW: last {window_hours}h — {len(headlines)} distinct stories\n\n"
        f"HEADLINES (newest first; relevance is the mapping to {asset}):\n" + "\n".join(headlines) + "\n\n"
        f"{impact_block}\n\n"
        "Synthesize the news flow into one combined directional lean for the asset with a "
        "confidence, name the key drivers and upcoming risk events, and list what you discounted."
    )


class NewsSynthesizer:
    """Runs one structured LLM synthesis per operator request (no persistence)."""

    def __init__(
        self,
        *,
        resolve_backend: BackendResolver,
        prompt_version: str = "news-synthesis-v1",
        max_tokens: int = 1400,
    ) -> None:
        self._resolve_backend = resolve_backend
        self._prompt_version = prompt_version
        self._max_tokens = max_tokens

    async def synthesize(
        self,
        *,
        asset: str,
        articles: list[dict[str, Any]],
        completed: list[dict[str, Any]],
        window_hours: int,
        now: datetime,
        requested_backend: str | None = None,
        model_name: str | None = None,
        language: Language = DEFAULT_LANGUAGE,
    ) -> tuple[NewsSynthesis, dict[str, str]]:
        llm, model, backend = await self._resolve_backend(requested_backend, model_name)
        result = await llm.structured_call(
            system=localize_system(_SYNTHESIS_SYSTEM, language),
            user=build_synthesis_prompt(
                asset=asset, articles=articles, completed=completed, window_hours=window_hours, now=now
            ),
            tool_name=_SYNTHESIS_TOOL,
            input_schema=synthesis_json_schema(),
            model=model,
            max_tokens=self._max_tokens,
        )
        synthesis = NewsSynthesis.model_validate(result.data).model_copy(update={"disclaimer": RESEARCH_DISCLAIMER})
        meta = {
            "backend": backend,
            "model": result.model_id or model,
            "prompt_version": localized_prompt_version(self._prompt_version, language),
        }
        logger.info(
            "news_synthesis_done",
            asset=asset,
            direction=synthesis.direction.value,
            confidence=synthesis.confidence,
            articles=len(articles),
            prior_reads=len(completed),
            backend=backend,
        )
        return synthesis, meta

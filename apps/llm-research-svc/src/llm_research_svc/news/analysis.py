"""Manual AI news analysis worker.

Operator-only: analyses exist solely because someone clicked "Analyze with AI"
in the dashboard (rows in ``news.ai_analyses`` with status ``queued``). This
worker claims queued rows (SKIP LOCKED — safe under concurrency), resolves the
LLM backend for the row (per-analysis override → runtime control → default),
runs one structured LLM call, validates the output **server-side** against the
strict :class:`~llm_research_svc.news.models.NewsAiAnalysis` schema, and
persists the result. Bounded attempts; a persistent failure lands as
``failed`` with the error preserved.

Impact-coverage guarantee: an analysis of an article with mapped direct or
indirect assets MUST assess each of them in ``primary_assets`` (direction,
confidence, horizon, reasoning — ``uncertain`` with low confidence is a valid
assessment). A response without them fails validation and is retried, so a
"completed" analysis always carries the pair-impact view the dashboard exists
to show.

Safety properties (enforced, not by convention):

* The output schema has no fields that can express a trade instruction.
* The research-only disclaimer is overwritten server-side after validation.
* Nothing is published to NATS; results are DB + dashboard only.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from typing import Any

from platform_llm.base import LLMClient
from platform_llm.language import (
    Language,
    language_of_prompt_version,
    localize_system,
    localized_prompt_version,
)

from llm_research_svc.news.models import (
    RESEARCH_DISCLAIMER,
    AnalysisRiskFlag,
    NewsAiAnalysis,
)
from llm_research_svc.news.observability import news_analysis_queue_depth, news_analysis_total
from llm_research_svc.news.store import PostgresNewsStore
from platform_observability import get_logger

logger = get_logger(__name__)

_ANALYSIS_TOOL = "analyze_news_impact"

#: Resolves the (client, model, backend_name) to use for one analysis.
#: ``requested_backend`` is the row's per-analysis override (None = control).
BackendResolver = Callable[[str | None, str | None], Awaitable[tuple[LLMClient, str, str]]]

_SYSTEM = (
    "You are a skeptical crypto market research analyst. Assess the likely market "
    "impact of ONE news article for the listed assets.\n"
    "Rules you must follow:\n"
    "- Separate FACTS stated in the article (article_facts) from your INFERENCE (reasoning).\n"
    "- For EVERY asset listed under REQUIRED IMPACT ASSESSMENTS you MUST return an entry in "
    "primary_assets with direction, confidence, impact_horizon, expected_volatility and "
    "reasoning. No view is itself a view: use direction 'uncertain' with low confidence. "
    "Never omit a required asset.\n"
    "- Be skeptical about causality: news is often already priced in, recycled, or rumor.\n"
    "- Express uncertainty explicitly: use direction 'uncertain' and low confidence freely.\n"
    "- Never invent facts, numbers, or quotes that are not in the provided text.\n"
    "- You must NOT provide buy/sell instructions, position sizing, leverage, entries, "
    "exits, stop-losses, or take-profits. This is research interpretation only.\n"
    "- Flag risks: rumor, opinion, old_news, already_priced_in, ambiguous_mapping, "
    "source_reliability, headline_only (when only the headline is available), clickbait.\n"
    "- Only include additional assets when genuinely affected. Answer via the tool."
)

_MAX_BODY_CHARS = 12_000


class MissingImpactError(ValueError):
    """The model omitted the impact assessment for one or more mapped assets."""


class AnalysisCancelledError(RuntimeError):
    """The operator cancelled the analysis while its LLM call was in flight."""


def analysis_json_schema(*, min_impacts: int = 0) -> dict[str, Any]:
    """Strict JSON schema for the structured LLM call (mirrors NewsAiAnalysis).

    ``min_impacts`` > 0 marks ``primary_assets`` as required with that many
    entries. Schema-constrained backends (Ollama ``format``) then physically
    cannot return an impact-less analysis — prompts alone proved insufficient
    for small local models, which default to the lazy empty list.
    """
    schema = NewsAiAnalysis.model_json_schema()
    schema.pop("title", None)
    if min_impacts > 0:
        required = list(schema.get("required", []))
        if "primary_assets" not in required:
            required.append("primary_assets")
        schema["required"] = required
        schema["properties"]["primary_assets"]["minItems"] = min_impacts
    return schema


def required_impact_assets(article: dict[str, Any], *, universe: list[str]) -> list[str]:
    """Base assets the analysis MUST assess: direct/indirect mappings in the universe."""
    universe_bases = {s.split("-")[0] for s in universe}
    assets = article.get("assets") or []
    required = {
        str(a["asset"])
        for a in assets
        if a.get("relevance") in ("direct", "indirect") and str(a.get("asset")) in universe_bases
    }
    return sorted(required)


def build_user_prompt(article: dict[str, Any], *, universe: list[str]) -> str:
    """Render one article into the analysis prompt (point-in-time, no live data)."""
    body = str(article.get("body") or "")
    body_note = body[:_MAX_BODY_CHARS] if body else "(article body unavailable — headline and metadata only)"
    assets = article.get("assets") or []
    mapped = ", ".join(f"{a['asset']} ({a['relevance']})" for a in assets) or "none mapped"
    required = required_impact_assets(article, universe=universe)
    required_note = (
        f"REQUIRED IMPACT ASSESSMENTS (each must appear in primary_assets): {', '.join(required)}\n"
        if required
        else "REQUIRED IMPACT ASSESSMENTS: none mapped — include only assets genuinely affected.\n"
    )
    return (
        f"ARTICLE\n"
        f"Title: {article.get('title', '')}\n"
        f"Publisher: {article.get('publisher', '') or 'unknown'}\n"
        f"Published at (UTC): {article.get('published_at', '')} "
        f"(precision: {article.get('published_at_precision', 'unknown')})\n"
        f"URL: {article.get('canonical_url', '')}\n"
        f"Mapped assets (heuristic, may be wrong — flag ambiguous_mapping if so): {mapped}\n"
        f"{required_note}"
        f"Tradeable universe (use base symbols like BTC): {', '.join(universe)}\n\n"
        f"BODY:\n{body_note}\n"
    )


def _base_symbol(symbol: str) -> str:
    """'BTC-USDT' / 'BTC/USDT' / 'btc' → 'BTC' (models mix pair and base forms)."""
    return symbol.split("-")[0].split("/")[0].strip().upper()


def validate_analysis(
    data: dict[str, Any],
    *,
    headline_only: bool,
    required_assets: list[str] | None = None,
) -> NewsAiAnalysis:
    """Server-side validation + hardening of raw LLM output.

    Raises pydantic.ValidationError on schema violations and
    :class:`MissingImpactError` when a mapped asset was not assessed — both
    count as failed attempts and trigger a retry. Impact symbols are
    normalized to base form (calibration and the dashboard key on it).
    Regardless of what the model produced, the disclaimer is forced to the
    canonical string and ``headline_only`` is flagged when the article body
    was unavailable.
    """
    analysis = NewsAiAnalysis.model_validate(data)
    normalized = [
        impact.model_copy(update={"symbol": _base_symbol(impact.symbol)}) for impact in analysis.primary_assets
    ]
    if required_assets:
        assessed = {impact.symbol for impact in normalized}
        missing = [asset for asset in required_assets if asset not in assessed]
        if missing:
            raise MissingImpactError(
                f"analysis omitted required impact assessment(s) for {', '.join(missing)} — "
                "every mapped direct/indirect asset needs direction + confidence + reasoning "
                f"(model assessed: {sorted(assessed) or 'none'})"
            )
    flags = list(analysis.risk_flags)
    if headline_only and AnalysisRiskFlag.HEADLINE_ONLY not in flags:
        flags.append(AnalysisRiskFlag.HEADLINE_ONLY)
    return analysis.model_copy(
        update={"disclaimer": RESEARCH_DISCLAIMER, "risk_flags": flags, "primary_assets": normalized}
    )


class NewsAnalysisWorker:
    """Claims queued analyses and processes them one at a time."""

    def __init__(
        self,
        *,
        store: PostgresNewsStore,
        resolve_backend: BackendResolver,
        prompt_version: str,
        universe: list[str],
        max_attempts: int = 2,
        max_tokens: int = 2048,
        stale_running_after_s: int = 900,
        cancel_poll_s: float = 2.0,
    ) -> None:
        self._store = store
        self._resolve_backend = resolve_backend
        self._prompt_version = prompt_version
        self._universe = universe
        self._max_attempts = max_attempts
        self._max_tokens = max_tokens
        self._stale_running_after_s = stale_running_after_s
        self._cancel_poll_s = cancel_poll_s

    async def run_once(self) -> bool:
        """Process at most one queued analysis. Returns True when one was claimed."""
        # Reclaim rows orphaned in 'running' (service restart mid-call) — they
        # would otherwise be stuck forever: claims only ever select 'queued'.
        try:
            reclaimed = await self._store.requeue_stale_running(
                stale_after_s=self._stale_running_after_s, max_attempts=self._max_attempts
            )
            if reclaimed:
                logger.warning("news_analysis_stale_reclaimed", count=reclaimed)
        except Exception:  # noqa: BLE001 — the sweep must never block the queue
            logger.exception("news_analysis_stale_sweep_error")

        claim = await self._store.claim_next_analysis()
        if claim is None:
            news_analysis_queue_depth.set(0)
            return False
        analysis_id = str(claim["analysis_id"])
        article_id = str(claim["article_id"])
        requested_backend = claim.get("backend")
        requested_model = claim.get("requested_model")
        # The queue's prompt_version carries the requested output language
        # (written at queue time; legacy/empty rows → en).
        language = language_of_prompt_version(str(claim.get("prompt_version") or ""))
        try:
            await self._process(analysis_id, article_id, requested_backend, requested_model, language)
        except Exception as exc:  # noqa: BLE001 — failure is a recorded outcome
            status = await self._store.fail_or_requeue_analysis(
                analysis_id, error=f"{type(exc).__name__}: {exc}", max_attempts=self._max_attempts
            )
            news_analysis_total.labels(outcome=status).inc()
            logger.warning(
                "news_analysis_failed",
                analysis_id=analysis_id,
                article_id=article_id,
                status=status,
                error=str(exc),
            )
        return True

    async def _process(
        self,
        analysis_id: str,
        article_id: str,
        requested_backend: str | None,
        requested_model: str | None,
        language: Language,
    ) -> None:
        article = await self._store.get_article(article_id)
        if article is None:
            raise RuntimeError(f"article {article_id} not found")
        headline_only = not (article.get("body") or "").strip()
        required = required_impact_assets(article, universe=self._universe)

        llm, model, backend = await self._resolve_backend(requested_backend, requested_model)
        result = await self._call_watching_cancel(
            analysis_id,
            llm.structured_call(
                system=localize_system(_SYSTEM, language),
                user=build_user_prompt(article, universe=self._universe),
                tool_name=_ANALYSIS_TOOL,
                input_schema=analysis_json_schema(min_impacts=len(required)),
                model=model,
                max_tokens=self._max_tokens,
            ),
        )
        analysis = validate_analysis(result.data, headline_only=headline_only, required_assets=required)

        await self._store.complete_analysis(
            analysis_id,
            result=analysis.model_dump(mode="json"),
            model_id=result.model_id or model,
            prompt_version=localized_prompt_version(self._prompt_version, language),
            backend=backend,
        )
        news_analysis_total.labels(outcome="completed").inc()
        logger.info(
            "news_analysis_completed",
            analysis_id=analysis_id,
            article_id=article_id,
            model_id=result.model_id or model,
            backend=backend,
            assets=[a.symbol for a in analysis.primary_assets],
        )

    async def _call_watching_cancel(self, analysis_id: str, call_coro: Any) -> Any:
        """Run the LLM call while polling for an operator cancel.

        The worker is serial: a slow backend (a CLI run can take minutes) would
        otherwise hold the whole queue hostage even after the row was
        cancelled. On cancel the call task is cancelled — which kills the
        CLI subprocess via the runner's CancelledError handler — and the
        queue moves on immediately.
        """
        call = asyncio.ensure_future(call_coro)
        try:
            while True:
                done, _ = await asyncio.wait({call}, timeout=self._cancel_poll_s)
                if call in done:
                    return call.result()
                row = await self._store.get_analysis(analysis_id)
                if row is None or row.get("status") != "running":
                    raise AnalysisCancelledError(f"analysis {analysis_id} cancelled while the LLM call was in flight")
        finally:
            if not call.done():
                call.cancel()
                # CancelledError is BaseException (not Exception) since 3.8 —
                # it must be suppressed explicitly or it escapes the worker.
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await call

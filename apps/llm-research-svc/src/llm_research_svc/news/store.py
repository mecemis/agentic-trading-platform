"""Postgres-backed news store (``news`` schema, migration 0034).

Follows the research-store idioms: raw SQL via SQLAlchemy ``text()``,
``INSERT … ON CONFLICT DO NOTHING RETURNING`` as the authoritative
idempotency guard (never rowcount — asyncpg reports -1 on ON CONFLICT), and
one short-lived session per operation.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from llm_research_svc.news.models import AssetMapping, ContentStatus, FeedbackVerdict, NewsItemDraft

_LIST_COLUMNS = """
    a.article_id, a.title, a.publisher, a.canonical_url, a.source, a.source_url,
    a.published_at, a.published_at_precision, a.content_status, a.ingested_at,
    COALESCE(a.cluster_id, a.article_id) AS cluster_id,
    (SELECT COUNT(*) FROM news.articles c
     WHERE COALESCE(c.cluster_id, c.article_id) = COALESCE(a.cluster_id, a.article_id)) AS cluster_size
"""

_ASSETS_LATERAL = """
    LEFT JOIN LATERAL (
        SELECT COALESCE(jsonb_agg(jsonb_build_object(
                   'asset', m2.asset, 'symbol', m2.symbol, 'relevance', m2.relevance,
                   'match_source', m2.match_source, 'confidence', m2.confidence
               ) ORDER BY m2.asset), '[]'::jsonb) AS assets
        FROM news.article_assets m2 WHERE m2.article_id = a.article_id
    ) asset_agg ON TRUE
"""

_ANALYSIS_LATERAL = """
    LEFT JOIN LATERAL (
        SELECT q.analysis_id, q.status FROM news.ai_analyses q
        WHERE q.article_id = a.article_id
        ORDER BY q.requested_at DESC LIMIT 1
    ) an ON TRUE
"""


def _row_to_dict(row: Any) -> dict[str, Any]:
    data = dict(row._mapping)
    for key, value in data.items():
        if isinstance(value, str) and key in ("assets", "result"):
            data[key] = json.loads(value)
    return data


class PostgresNewsStore:
    """All reads/writes for articles, asset mappings and AI analyses."""

    def __init__(self, *, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    # ------------------------------------------------------------------ ingest

    async def insert_article(self, draft: NewsItemDraft) -> str | None:
        """Insert one article; returns the new article_id or None on duplicate."""
        async with self._session_factory() as session:
            result = await session.execute(
                text(
                    """
                    INSERT INTO news.articles (
                        dedup_key, canonical_url, title, publisher, source, source_url,
                        raw_tags, published_at, published_at_precision, body
                    ) VALUES (
                        :dedup_key, :canonical_url, :title, :publisher, :source, :source_url,
                        CAST(:raw_tags AS JSONB), :published_at, :precision, :body
                    )
                    ON CONFLICT (dedup_key) DO NOTHING
                    RETURNING article_id
                    """
                ),
                {
                    "dedup_key": draft.dedup_key,
                    "canonical_url": draft.canonical_url,
                    "title": draft.title,
                    "publisher": draft.publisher,
                    "source": draft.source,
                    "source_url": draft.source_url,
                    "raw_tags": json.dumps(draft.raw_tags),
                    "published_at": draft.published_at,
                    "precision": draft.published_at_precision.value,
                    "body": draft.summary,
                },
            )
            row = result.first()
            await session.commit()
        return str(row[0]) if row is not None else None

    async def add_article_assets(self, article_id: str, mappings: list[AssetMapping]) -> None:
        """Add mapping edges; existing (article, asset, relevance) rows win."""
        if not mappings:
            return
        async with self._session_factory() as session:
            for m in mappings:
                await session.execute(
                    text(
                        """
                        INSERT INTO news.article_assets
                            (article_id, asset, symbol, relevance, match_source, matched_alias, confidence)
                        VALUES (:article_id, :asset, :symbol, :relevance, :match_source, :matched_alias, :confidence)
                        ON CONFLICT (article_id, asset, relevance) DO NOTHING
                        """
                    ),
                    {
                        "article_id": article_id,
                        "asset": m.asset,
                        "symbol": m.symbol,
                        "relevance": m.relevance.value,
                        "match_source": m.match_source.value,
                        "matched_alias": m.matched_alias,
                        "confidence": m.confidence,
                    },
                )
            await session.commit()

    async def recent_cluster_candidates(self, *, within_hours: int = 72, limit: int = 400) -> list[dict[str, Any]]:
        """Recent (cluster_id, title) pairs for similarity matching at ingest."""
        async with self._session_factory() as session:
            result = await session.execute(
                text(
                    """
                    SELECT COALESCE(cluster_id, article_id) AS cluster_id, title FROM news.articles
                    WHERE ingested_at > now() - make_interval(hours => :hours)
                    ORDER BY ingested_at DESC
                    LIMIT :limit
                    """
                ),
                {"hours": within_hours, "limit": limit},
            )
            return [dict(row._mapping) for row in result]

    async def set_cluster(self, article_id: str, cluster_id: str) -> None:
        async with self._session_factory() as session:
            await session.execute(
                text("UPDATE news.articles SET cluster_id = :cluster_id WHERE article_id = :article_id"),
                {"article_id": article_id, "cluster_id": cluster_id},
            )
            await session.commit()

    async def pending_content(self, *, limit: int) -> list[dict[str, Any]]:
        """Newest articles still awaiting a body-extraction attempt."""
        async with self._session_factory() as session:
            result = await session.execute(
                text(
                    """
                    SELECT article_id, canonical_url, title
                    FROM news.articles
                    WHERE content_status = 'pending'
                    ORDER BY published_at DESC
                    LIMIT :limit
                    """
                ),
                {"limit": limit},
            )
            return [dict(row._mapping) for row in result]

    async def set_content(
        self,
        article_id: str,
        *,
        status: ContentStatus,
        body: str,
        error: str,
        fetched_at: datetime,
    ) -> None:
        async with self._session_factory() as session:
            await session.execute(
                text(
                    """
                    UPDATE news.articles
                    SET content_status = :status,
                        -- A failed extraction must not clobber a source-provided
                        -- summary already stored as the body.
                        body = CASE WHEN :body = '' THEN body ELSE :body END,
                        content_error = :error,
                        content_fetched_at = :fetched_at
                    WHERE article_id = :article_id
                    """
                ),
                {
                    "article_id": article_id,
                    "status": status.value,
                    "body": body,
                    "error": error,
                    "fetched_at": fetched_at,
                },
            )
            await session.commit()

    # ------------------------------------------------------------------- reads

    async def list_articles(
        self,
        *,
        asset: str | None,
        include_broad: bool,
        limit: int,
        before: datetime | None,
    ) -> list[dict[str, Any]]:
        """Newest-first article listing, optionally filtered to one base asset."""
        params: dict[str, Any] = {"limit": limit, "before": before}
        if asset is not None:
            params["asset"] = asset.upper()
            params["include_broad"] = include_broad
            sql = f"""
                SELECT {_LIST_COLUMNS},
                       rel.relevance, rel.matched_alias, rel.confidence,
                       asset_agg.assets, an.analysis_id AS latest_analysis_id, an.status AS analysis_status
                FROM news.articles a
                JOIN LATERAL (
                    SELECT m.relevance, m.matched_alias, m.confidence
                    FROM news.article_assets m
                    WHERE m.article_id = a.article_id AND m.asset = :asset
                    ORDER BY CASE m.relevance
                        WHEN 'direct' THEN 0 WHEN 'indirect' THEN 1 ELSE 2 END
                    LIMIT 1
                ) rel ON TRUE
                {_ASSETS_LATERAL}
                {_ANALYSIS_LATERAL}
                WHERE (CAST(:include_broad AS BOOLEAN) OR rel.relevance <> 'broad_market')
                  AND (CAST(:before AS TIMESTAMPTZ) IS NULL OR a.published_at < :before)
                ORDER BY a.published_at DESC, a.ingested_at DESC
                LIMIT :limit
            """
        else:
            sql = f"""
                SELECT {_LIST_COLUMNS},
                       NULL AS relevance, NULL AS matched_alias, NULL AS confidence,
                       asset_agg.assets, an.analysis_id AS latest_analysis_id, an.status AS analysis_status
                FROM news.articles a
                {_ASSETS_LATERAL}
                {_ANALYSIS_LATERAL}
                WHERE (CAST(:before AS TIMESTAMPTZ) IS NULL OR a.published_at < :before)
                ORDER BY a.published_at DESC, a.ingested_at DESC
                LIMIT :limit
            """
        async with self._session_factory() as session:
            result = await session.execute(text(sql), params)
            return [_row_to_dict(row) for row in result]

    async def get_article(self, article_id: str) -> dict[str, Any] | None:
        async with self._session_factory() as session:
            result = await session.execute(
                text(
                    f"""
                    SELECT a.article_id, a.dedup_key, a.canonical_url, a.title, a.publisher,
                           a.source, a.source_url, a.raw_tags, a.published_at,
                           a.published_at_precision, a.body, a.content_status, a.content_error,
                           a.content_fetched_at, a.ingested_at, asset_agg.assets
                    FROM news.articles a
                    {_ASSETS_LATERAL}
                    WHERE a.article_id = :article_id
                    """
                ),
                {"article_id": article_id},
            )
            row = result.first()
            if row is None:
                return None
            article = _row_to_dict(row)
            if isinstance(article.get("raw_tags"), str):
                article["raw_tags"] = json.loads(article["raw_tags"])

            analyses = await session.execute(
                text(
                    """
                    SELECT analysis_id, status, requested_by, requested_at, started_at,
                           completed_at, model_id, prompt_version, result, error, attempts,
                           backend
                    FROM news.ai_analyses
                    WHERE article_id = :article_id
                    ORDER BY requested_at DESC
                    """
                ),
                {"article_id": article_id},
            )
            article["analyses"] = [_row_to_dict(r) for r in analyses]

            feedback = await session.execute(
                text(
                    """
                    SELECT feedback_id, target, asset, analysis_id, verdict, note,
                           submitted_by, submitted_at
                    FROM news.feedback
                    WHERE article_id = :article_id
                    ORDER BY submitted_at DESC
                    """
                ),
                {"article_id": article_id},
            )
            article["feedback"] = [dict(r._mapping) for r in feedback]
        return article

    # --------------------------------------------------------------- analyses

    async def queue_analysis(
        self,
        article_id: str,
        *,
        requested_by: str,
        backend: str | None = None,
        model: str | None = None,
        prompt_version: str = "",
    ) -> dict[str, Any] | None:
        """Queue an analysis; idempotent — returns the active row if one exists.

        ``backend`` is the operator's per-analysis source override (NULL = the
        job's pick at claim time); ``model`` the model within it (NULL = the
        job's pick or the backend's default). ``prompt_version`` is the
        requested (language-suffixed) version — the worker reads the output
        language from it and confirms the final value at completion. None when
        the article does not exist.
        """
        async with self._session_factory() as session:
            exists = await session.execute(
                text("SELECT 1 FROM news.articles WHERE article_id = :article_id"),
                {"article_id": article_id},
            )
            if exists.first() is None:
                return None
            # Return the FULL analysis shape (same columns as get_analysis):
            # the dashboard seeds its analysis cache with this response, and a
            # partial payload (missing ``result``/``error``) crashed the modal
            # render guard (`result !== null` is true for undefined).
            result = await session.execute(
                text(
                    """
                    INSERT INTO news.ai_analyses (article_id, requested_by, backend, requested_model, prompt_version)
                    VALUES (:article_id, :requested_by, :backend, :model, :prompt_version)
                    ON CONFLICT (article_id) WHERE status IN ('queued', 'running') DO NOTHING
                    RETURNING analysis_id, article_id, status, requested_by, requested_at,
                              started_at, completed_at, model_id, prompt_version, result,
                              error, attempts, backend
                    """
                ),
                {
                    "article_id": article_id,
                    "requested_by": requested_by,
                    "backend": backend,
                    "model": model,
                    "prompt_version": prompt_version,
                },
            )
            row = result.first()
            if row is None:
                result = await session.execute(
                    text(
                        """
                        SELECT analysis_id, article_id, status, requested_by, requested_at,
                               started_at, completed_at, model_id, prompt_version, result,
                               error, attempts, backend
                        FROM news.ai_analyses
                        WHERE article_id = :article_id AND status IN ('queued', 'running')
                        ORDER BY requested_at DESC LIMIT 1
                        """
                    ),
                    {"article_id": article_id},
                )
                row = result.first()
            await session.commit()
        return _row_to_dict(row) if row is not None else None

    async def claim_next_analysis(self) -> dict[str, Any] | None:
        """Atomically claim the oldest queued analysis (SKIP LOCKED)."""
        async with self._session_factory() as session:
            result = await session.execute(
                text(
                    """
                    UPDATE news.ai_analyses
                    SET status = 'running', started_at = now(), attempts = attempts + 1
                    WHERE analysis_id = (
                        SELECT analysis_id FROM news.ai_analyses
                        WHERE status = 'queued'
                        ORDER BY requested_at ASC
                        FOR UPDATE SKIP LOCKED
                        LIMIT 1
                    )
                    RETURNING analysis_id, article_id, attempts, backend, requested_model, prompt_version
                    """
                )
            )
            row = result.first()
            await session.commit()
        return dict(row._mapping) if row is not None else None

    async def complete_analysis(
        self,
        analysis_id: str,
        *,
        result: dict[str, Any],
        model_id: str,
        prompt_version: str,
        backend: str | None = None,
    ) -> None:
        async with self._session_factory() as session:
            await session.execute(
                text(
                    """
                    UPDATE news.ai_analyses
                    SET status = 'completed', completed_at = now(), error = '',
                        result = CAST(:result AS JSONB), model_id = :model_id,
                        prompt_version = :prompt_version,
                        backend = COALESCE(:backend, backend)
                    WHERE analysis_id = :analysis_id
                      AND status = 'running'  -- an operator cancel must not be overwritten
                    """
                ),
                {
                    "analysis_id": analysis_id,
                    "result": json.dumps(result),
                    "model_id": model_id,
                    "backend": backend,
                    "prompt_version": prompt_version,
                },
            )
            await session.commit()

    async def fail_or_requeue_analysis(self, analysis_id: str, *, error: str, max_attempts: int) -> str:
        """Requeue for another attempt, or mark failed once attempts are exhausted.

        Returns the resulting status. A row the operator cancelled mid-flight
        stays ``cancelled`` (the guard makes this update a no-op).
        """
        async with self._session_factory() as session:
            result = await session.execute(
                text(
                    """
                    UPDATE news.ai_analyses
                    SET status = CASE WHEN attempts >= :max_attempts THEN 'failed' ELSE 'queued' END,
                        completed_at = CASE WHEN attempts >= :max_attempts THEN now() ELSE NULL END,
                        error = :error
                    WHERE analysis_id = :analysis_id
                      AND status = 'running'  -- an operator cancel must not be overwritten
                    RETURNING status
                    """
                ),
                {"analysis_id": analysis_id, "error": error[:2000], "max_attempts": max_attempts},
            )
            row = result.first()
            await session.commit()
        return str(row[0]) if row is not None else "cancelled"

    async def cancel_analysis(self, analysis_id: str) -> dict[str, Any] | None:
        """Operator cancel: terminal ``cancelled`` for a queued/running analysis.

        Returns the full updated row, or None when the analysis does not exist
        or is already terminal. The worker cannot be interrupted mid-LLM-call,
        but its completion/failure writes are guarded on ``status='running'``,
        so a cancelled row stays cancelled and re-analysis becomes possible
        immediately (the active-row unique index only covers queued/running).
        """
        async with self._session_factory() as session:
            result = await session.execute(
                text(
                    """
                    UPDATE news.ai_analyses
                    SET status = 'cancelled', completed_at = now(), error = 'cancelled by operator'
                    WHERE analysis_id = :analysis_id AND status IN ('queued', 'running')
                    RETURNING analysis_id, article_id, status, requested_by, requested_at,
                              started_at, completed_at, model_id, prompt_version, result,
                              error, attempts, backend
                    """
                ),
                {"analysis_id": analysis_id},
            )
            row = result.first()
            await session.commit()
        return _row_to_dict(row) if row is not None else None

    async def requeue_stale_running(self, *, stale_after_s: int, max_attempts: int) -> int:
        """Reclaim ``running`` rows whose worker died (service restart, crash).

        Nothing else ever moves a running row, so anything running longer than
        the worst-case LLM budget is orphaned: requeue it while attempts
        remain, else mark it failed. Returns the number of rows reclaimed.
        """
        async with self._session_factory() as session:
            result = await session.execute(
                text(
                    """
                    UPDATE news.ai_analyses
                    SET status = CASE WHEN attempts >= :max_attempts THEN 'failed' ELSE 'queued' END,
                        completed_at = CASE WHEN attempts >= :max_attempts THEN now() ELSE NULL END,
                        error = 'stale running analysis reclaimed (worker restarted or timed out)'
                    WHERE status = 'running'
                      AND started_at < now() - make_interval(secs => :stale_after_s)
                    RETURNING analysis_id
                    """
                ),
                {"stale_after_s": stale_after_s, "max_attempts": max_attempts},
            )
            rows = result.all()
            await session.commit()
        return len(rows)

    async def list_completed_analyses(self, *, asset: str, limit: int, since: datetime) -> list[dict[str, Any]]:
        """Latest completed analysis per article mapped to ``asset``, newest-published first.

        Batch reader for the synthesis feature: one query instead of a
        ``get_analysis`` round-trip per article. ``result`` is the validated
        ``NewsAiAnalysis`` payload; the caller picks this asset's impact out
        of ``primary_assets``.
        """
        async with self._session_factory() as session:
            result = await session.execute(
                text(
                    """
                    SELECT article_id, title, publisher, published_at, relevance, analysis_id, result
                    FROM (
                        SELECT DISTINCT ON (a.article_id)
                            a.article_id, a.title, a.publisher, a.published_at,
                            rel.relevance, an.analysis_id, an.result, an.completed_at
                        FROM news.ai_analyses an
                        JOIN news.articles a ON a.article_id = an.article_id
                        JOIN LATERAL (
                            SELECT m.relevance FROM news.article_assets m
                            WHERE m.article_id = a.article_id AND m.asset = :asset
                            ORDER BY CASE m.relevance
                                WHEN 'direct' THEN 0 WHEN 'indirect' THEN 1 ELSE 2 END
                            LIMIT 1
                        ) rel ON TRUE
                        WHERE an.status = 'completed' AND a.published_at >= :since
                        ORDER BY a.article_id, an.completed_at DESC
                    ) latest
                    ORDER BY published_at DESC
                    LIMIT :limit
                    """
                ),
                {"asset": asset.upper(), "since": since, "limit": limit},
            )
            rows = result.all()
        return [_row_to_dict(row) for row in rows]

    async def get_analysis(self, analysis_id: str) -> dict[str, Any] | None:
        async with self._session_factory() as session:
            result = await session.execute(
                text(
                    """
                    SELECT analysis_id, article_id, status, requested_by, requested_at,
                           started_at, completed_at, model_id, prompt_version, result,
                           error, attempts, backend
                    FROM news.ai_analyses
                    WHERE analysis_id = :analysis_id
                    """
                ),
                {"analysis_id": analysis_id},
            )
            row = result.first()
        return _row_to_dict(row) if row is not None else None

    # ---------------------------------------------------------------- feedback

    async def submit_mapping_feedback(
        self,
        article_id: str,
        *,
        asset: str,
        verdict: FeedbackVerdict,
        note: str,
        submitted_by: str,
    ) -> dict[str, Any] | None:
        """Latest-wins verdict on one article→asset edge. None if the edge doesn't exist."""
        async with self._session_factory() as session:
            edge = await session.execute(
                text("SELECT 1 FROM news.article_assets WHERE article_id = :article_id AND asset = :asset LIMIT 1"),
                {"article_id": article_id, "asset": asset.upper()},
            )
            if edge.first() is None:
                return None
            result = await session.execute(
                text(
                    """
                    INSERT INTO news.feedback (article_id, target, asset, verdict, note, submitted_by)
                    VALUES (:article_id, 'mapping', :asset, :verdict, :note, :submitted_by)
                    ON CONFLICT (article_id, asset) WHERE target = 'mapping'
                    DO UPDATE SET verdict = EXCLUDED.verdict, note = EXCLUDED.note,
                                  submitted_by = EXCLUDED.submitted_by, submitted_at = now()
                    RETURNING feedback_id, article_id, target, asset, analysis_id, verdict,
                              note, submitted_by, submitted_at
                    """
                ),
                {
                    "article_id": article_id,
                    "asset": asset.upper(),
                    "verdict": verdict.value,
                    "note": note[:2000],
                    "submitted_by": submitted_by,
                },
            )
            row = result.first()
            await session.commit()
        return dict(row._mapping) if row is not None else None

    async def submit_analysis_feedback(
        self,
        analysis_id: str,
        *,
        verdict: FeedbackVerdict,
        note: str,
        submitted_by: str,
    ) -> dict[str, Any] | None:
        """Latest-wins verdict on one completed analysis. None if not found/completed."""
        async with self._session_factory() as session:
            target = await session.execute(
                text(
                    "SELECT article_id FROM news.ai_analyses WHERE analysis_id = :analysis_id AND status = 'completed'"
                ),
                {"analysis_id": analysis_id},
            )
            target_row = target.first()
            if target_row is None:
                return None
            result = await session.execute(
                text(
                    """
                    INSERT INTO news.feedback (article_id, target, analysis_id, verdict, note, submitted_by)
                    VALUES (:article_id, 'analysis', :analysis_id, :verdict, :note, :submitted_by)
                    ON CONFLICT (analysis_id) WHERE target = 'analysis'
                    DO UPDATE SET verdict = EXCLUDED.verdict, note = EXCLUDED.note,
                                  submitted_by = EXCLUDED.submitted_by, submitted_at = now()
                    RETURNING feedback_id, article_id, target, asset, analysis_id, verdict,
                              note, submitted_by, submitted_at
                    """
                ),
                {
                    "article_id": target_row[0],
                    "analysis_id": analysis_id,
                    "verdict": verdict.value,
                    "note": note[:2000],
                    "submitted_by": submitted_by,
                },
            )
            row = result.first()
            await session.commit()
        return dict(row._mapping) if row is not None else None

    async def list_feedback(self, *, limit: int) -> list[dict[str, Any]]:
        """Recent feedback across all articles (calibration/review export)."""
        async with self._session_factory() as session:
            result = await session.execute(
                text(
                    """
                    SELECT f.feedback_id, f.article_id, f.target, f.asset, f.analysis_id,
                           f.verdict, f.note, f.submitted_by, f.submitted_at, a.title
                    FROM news.feedback f
                    JOIN news.articles a ON a.article_id = f.article_id
                    ORDER BY f.submitted_at DESC
                    LIMIT :limit
                    """
                ),
                {"limit": limit},
            )
            return [dict(row._mapping) for row in result]

    # ------------------------------------------------------------- calibration

    async def analyses_needing_outcomes(self, *, limit: int = 200) -> list[dict[str, Any]]:
        """Completed analyses with at least one unlabeled asset impact."""
        async with self._session_factory() as session:
            result = await session.execute(
                text(
                    """
                    SELECT an.analysis_id, an.article_id, an.completed_at, an.result,
                           COALESCE(o.assets, ARRAY[]::varchar[]) AS labeled_assets
                    FROM news.ai_analyses an
                    LEFT JOIN LATERAL (
                        SELECT array_agg(ao.asset) AS assets
                        FROM news.analysis_outcomes ao
                        WHERE ao.analysis_id = an.analysis_id
                    ) o ON TRUE
                    WHERE an.status = 'completed'
                      AND an.result IS NOT NULL
                      AND COALESCE(cardinality(o.assets), 0)
                          < COALESCE(jsonb_array_length(an.result -> 'primary_assets'), 0)
                    ORDER BY an.completed_at ASC
                    LIMIT :limit
                    """
                ),
                {"limit": limit},
            )
            return [_row_to_dict(row) for row in result]

    async def analysis_operator_verdict(self, analysis_id: str) -> str | None:
        """The operator's direction verdict for one analysis, if recorded."""
        async with self._session_factory() as session:
            result = await session.execute(
                text("SELECT verdict FROM news.feedback WHERE analysis_id = :analysis_id AND target = 'analysis'"),
                {"analysis_id": analysis_id},
            )
            row = result.first()
        return str(row[0]) if row is not None else None

    async def record_analysis_outcome(self, row: Any) -> bool:
        """Insert one labeled outcome; False when already labeled (idempotent)."""
        async with self._session_factory() as session:
            result = await session.execute(
                text(
                    """
                    INSERT INTO news.analysis_outcomes (
                        analysis_id, asset, symbol, direction, confidence, impact_horizon,
                        anchored_at, horizon_end, price_start, price_end, realized_return,
                        direction_hit, brier, scoreable, unscoreable_reason, operator_verdict
                    ) VALUES (
                        :analysis_id, :asset, :symbol, :direction, :confidence, :impact_horizon,
                        :anchored_at, :horizon_end, :price_start, :price_end, :realized_return,
                        :direction_hit, :brier, :scoreable, :unscoreable_reason, :operator_verdict
                    )
                    ON CONFLICT (analysis_id, asset) DO NOTHING
                    RETURNING analysis_id
                    """
                ),
                {
                    "analysis_id": row.analysis_id,
                    "asset": row.asset,
                    "symbol": row.symbol,
                    "direction": row.direction,
                    "confidence": row.confidence,
                    "impact_horizon": row.impact_horizon,
                    "anchored_at": row.anchored_at,
                    "horizon_end": row.horizon_end,
                    "price_start": row.price_start,
                    "price_end": row.price_end,
                    "realized_return": row.realized_return,
                    "direction_hit": row.direction_hit,
                    "brier": row.brier,
                    "scoreable": row.scoreable,
                    "unscoreable_reason": row.unscoreable_reason,
                    "operator_verdict": row.operator_verdict,
                },
            )
            inserted = result.first() is not None
            await session.commit()
        return inserted

    async def calibration_summary(self) -> dict[str, Any]:
        """Aggregate calibration readout: overall, per horizon, per direction."""
        async with self._session_factory() as session:
            overall = await session.execute(
                text(
                    """
                    SELECT COUNT(*) AS total,
                           COUNT(*) FILTER (WHERE scoreable) AS scored,
                           AVG(confidence) FILTER (WHERE scoreable) AS mean_confidence,
                           AVG(CASE WHEN direction_hit THEN 1.0 ELSE 0.0 END)
                               FILTER (WHERE scoreable) AS hit_rate,
                           AVG(brier) FILTER (WHERE scoreable) AS mean_brier
                    FROM news.analysis_outcomes
                    """
                )
            )
            by_horizon = await session.execute(
                text(
                    """
                    SELECT impact_horizon,
                           COUNT(*) FILTER (WHERE scoreable) AS scored,
                           AVG(CASE WHEN direction_hit THEN 1.0 ELSE 0.0 END)
                               FILTER (WHERE scoreable) AS hit_rate,
                           AVG(brier) FILTER (WHERE scoreable) AS mean_brier
                    FROM news.analysis_outcomes
                    GROUP BY impact_horizon
                    ORDER BY impact_horizon
                    """
                )
            )
            by_direction = await session.execute(
                text(
                    """
                    SELECT direction,
                           COUNT(*) FILTER (WHERE scoreable) AS scored,
                           AVG(CASE WHEN direction_hit THEN 1.0 ELSE 0.0 END)
                               FILTER (WHERE scoreable) AS hit_rate,
                           AVG(brier) FILTER (WHERE scoreable) AS mean_brier
                    FROM news.analysis_outcomes
                    GROUP BY direction
                    ORDER BY direction
                    """
                )
            )
            agreement = await session.execute(
                text(
                    """
                    SELECT COUNT(*) AS with_verdict,
                           AVG(CASE WHEN (operator_verdict = 'correct') = direction_hit
                                    THEN 1.0 ELSE 0.0 END) AS operator_market_agreement
                    FROM news.analysis_outcomes
                    WHERE scoreable AND operator_verdict IS NOT NULL
                    """
                )
            )
            unscoreable = await session.execute(
                text(
                    """
                    SELECT unscoreable_reason, COUNT(*) AS n
                    FROM news.analysis_outcomes
                    WHERE NOT scoreable
                    GROUP BY unscoreable_reason
                    """
                )
            )
            overall_row = overall.first()
            agreement_row = agreement.first()
        return {
            "overall": dict(overall_row._mapping) if overall_row is not None else {},
            "by_horizon": [dict(r._mapping) for r in by_horizon],
            "by_direction": [dict(r._mapping) for r in by_direction],
            "operator_agreement": dict(agreement_row._mapping) if agreement_row is not None else {},
            "unscoreable": {str(r._mapping["unscoreable_reason"]): int(r._mapping["n"]) for r in unscoreable},
        }

    async def publisher_stats(self) -> list[dict[str, Any]]:
        """Per-publisher reliability signals from feedback + calibration.

        Fan-out-safe: each signal is aggregated in its own CTE before joining,
        so an article with N feedback rows never inflates another count.
        """
        async with self._session_factory() as session:
            result = await session.execute(
                text(
                    """
                    WITH art AS (
                        SELECT publisher,
                               COUNT(*) AS articles,
                               COUNT(*) FILTER (WHERE content_status = 'extracted') AS extracted,
                               MAX(published_at) AS latest_published_at
                        FROM news.articles
                        GROUP BY publisher
                    ),
                    maps AS (
                        SELECT a.publisher,
                               COUNT(*) AS mapping_feedback,
                               COUNT(*) FILTER (WHERE f.verdict = 'incorrect') AS mapping_incorrect
                        FROM news.feedback f
                        JOIN news.articles a ON a.article_id = f.article_id
                        WHERE f.target = 'mapping'
                        GROUP BY a.publisher
                    ),
                    calls AS (
                        SELECT a.publisher,
                               COUNT(*) FILTER (WHERE ao.scoreable) AS scored_calls,
                               AVG(CASE WHEN ao.direction_hit THEN 1.0 ELSE 0.0 END)
                                   FILTER (WHERE ao.scoreable) AS hit_rate,
                               AVG(ao.brier) FILTER (WHERE ao.scoreable) AS mean_brier
                        FROM news.analysis_outcomes ao
                        JOIN news.ai_analyses an ON an.analysis_id = ao.analysis_id
                        JOIN news.articles a ON a.article_id = an.article_id
                        GROUP BY a.publisher
                    )
                    SELECT art.publisher, art.articles, art.extracted, art.latest_published_at,
                           COALESCE(maps.mapping_feedback, 0) AS mapping_feedback,
                           COALESCE(maps.mapping_incorrect, 0) AS mapping_incorrect,
                           COALESCE(calls.scored_calls, 0) AS scored_calls,
                           calls.hit_rate, calls.mean_brier
                    FROM art
                    LEFT JOIN maps ON maps.publisher = art.publisher
                    LEFT JOIN calls ON calls.publisher = art.publisher
                    ORDER BY art.articles DESC
                    """
                )
            )
            return [dict(row._mapping) for row in result]

    # ------------------------------------------------------------------- ops

    async def status_summary(self) -> dict[str, Any]:
        async with self._session_factory() as session:
            articles = await session.execute(
                text(
                    """
                    SELECT COUNT(*) AS total, MAX(ingested_at) AS last_ingested_at,
                           COUNT(*) FILTER (WHERE content_status = 'extracted') AS extracted,
                           COUNT(*) FILTER (WHERE content_status = 'pending') AS content_pending
                    FROM news.articles
                    """
                )
            )
            analyses = await session.execute(text("SELECT status, COUNT(*) AS n FROM news.ai_analyses GROUP BY status"))
            article_row = articles.first()
            counts = {str(r._mapping["status"]): int(r._mapping["n"]) for r in analyses}
        summary = dict(article_row._mapping) if article_row is not None else {}
        summary["analyses"] = counts
        return summary

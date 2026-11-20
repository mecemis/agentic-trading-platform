"""Composition root for the news feature.

Builds the fetcher → robots gate → source/extractor → workers graph from
settings, mirroring the service's main ``wiring.py``. The analysis worker is
``None`` when no LLM backend is available — ingestion still runs and the
analyze endpoint reports 503.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from llm_research_svc.config import LLMResearchSettings
from llm_research_svc.control import ResearchControl
from llm_research_svc.llm.registry import LLMBackendRegistry
from llm_research_svc.news.analysis import NewsAnalysisWorker
from llm_research_svc.news.api import NewsApiContext
from llm_research_svc.news.calibration import NewsCalibrationWorker, make_price_at_fetcher
from llm_research_svc.news.equity_registry import EquityNewsUniverse
from llm_research_svc.news.extractor import ArticleExtractor
from llm_research_svc.news.http import HttpxFetcher
from llm_research_svc.news.mapping import AssetMapper
from llm_research_svc.news.robots import RobotsGate
from llm_research_svc.news.sources import NewsSource
from llm_research_svc.news.sources.alpaca_news import AlpacaNewsSource
from llm_research_svc.news.sources.finviz import FinvizNewsSource
from llm_research_svc.news.sources.rss import RssNewsSource
from llm_research_svc.news.store import PostgresNewsStore
from llm_research_svc.news.synthesis import NewsSynthesizer
from llm_research_svc.news.worker import NewsIngestWorker
from platform_observability import get_logger

logger = get_logger(__name__)


@dataclass
class NewsComponents:
    """Everything the lifespan needs to run + expose the news feature."""

    store: PostgresNewsStore
    ingest_worker: NewsIngestWorker
    analysis_worker: NewsAnalysisWorker | None
    calibration_worker: NewsCalibrationWorker
    api_context: NewsApiContext
    fetcher: HttpxFetcher


def build_news(
    settings: LLMResearchSettings,
    *,
    session_factory: async_sessionmaker[AsyncSession],
    registry: LLMBackendRegistry | None = None,
    control: ResearchControl | None = None,
) -> NewsComponents:
    """Assemble the news feature from settings.

    ``registry`` + ``control`` make the analysis worker backend-switchable at
    runtime (per-analysis override → control → default). Without them the
    analyze endpoint reports 503 — ingestion still runs.
    """
    fetcher = HttpxFetcher(
        user_agent=settings.news_user_agent,
        timeout_s=settings.news_content_timeout_s,
        max_bytes=settings.news_content_max_bytes,
        min_interval_s=settings.news_min_request_interval_s,
    )
    robots = RobotsGate(fetcher=fetcher, user_agent=settings.news_user_agent)
    store = PostgresNewsStore(session_factory=session_factory)
    # The equity universe follows what the platform actually ingests (market-data
    # derives it and re-seeds market_data.instruments), so news coverage widens
    # with coverage instead of trailing a second hardcoded list. The mapper keeps
    # a reference to the live set.
    equity_universe = EquityNewsUniverse(
        session_factory=session_factory,
        fallback=settings.equity_symbol_list,
        ttl_s=settings.news_equity_universe_ttl_s,
    )
    mapper = AssetMapper(universe=settings.symbol_list, equity_universe=equity_universe.symbols)
    extractor = ArticleExtractor(fetcher=fetcher, robots=robots) if settings.news_fetch_content else None

    sources: list[NewsSource] = [FinvizNewsSource(fetcher=fetcher, robots=robots, url=settings.news_finviz_url)]
    if settings.news_finviz_stock_url.strip():
        # Second Finviz index (stock/market rows with /quote.ashx badges,
        # equities lane E2.4). Same parser; articles dedup on canonical URL.
        sources.append(FinvizNewsSource(fetcher=fetcher, robots=robots, url=settings.news_finviz_stock_url.strip()))
    sources.extend(RssNewsSource(fetcher=fetcher, robots=robots, url=url) for url in settings.news_feed_url_list)

    # US-equity news. Symbol-tagged at the source, which is the only way an
    # equity ticker is allowed to match at all — see AssetMapper. Inert without
    # keys, so a deployment that has none simply carries on with crypto news.
    if settings.news_alpaca_enabled and settings.news_alpaca_api_key_id and settings.news_alpaca_api_secret_key:

        async def _equity_symbols() -> list[str]:
            return sorted(await equity_universe.refresh())

        sources.append(
            AlpacaNewsSource(
                api_key_id=settings.news_alpaca_api_key_id,
                api_secret_key=settings.news_alpaca_api_secret_key,
                symbols_source=_equity_symbols,
                base_url=settings.news_alpaca_base_url,
                lookback_minutes=settings.news_alpaca_lookback_minutes,
                limit_per_page=settings.news_alpaca_limit_per_page,
                timeout_s=settings.news_content_timeout_s,
            )
        )
    else:
        logger.info("alpaca_news_source_disabled", enabled=settings.news_alpaca_enabled)
    ingest_worker = NewsIngestWorker(
        sources=sources,
        store=store,
        mapper=mapper,
        extractor=extractor,
        content_max_per_cycle=settings.news_content_max_per_cycle,
    )

    analysis_worker: NewsAnalysisWorker | None = None
    synthesizer: NewsSynthesizer | None = None
    if registry is not None and control is not None:

        async def _resolve_backend(requested: str | None):  # noqa: ANN202 — BackendResolver
            state = await control.get_state()
            available = registry.available()
            backend = requested if requested in available else state.backend
            if backend not in available:
                backend = registry.default_backend
            # The control's model choice applies only to the control's own
            # backend; other backends use their configured defaults.
            model = state.model if backend == state.backend else None
            return registry.resolve(backend, model)

        analysis_worker = NewsAnalysisWorker(
            store=store,
            resolve_backend=_resolve_backend,
            prompt_version=f"news-{settings.prompt_version}",
            universe=settings.symbol_list,
            max_attempts=settings.news_analysis_max_attempts,
            max_tokens=settings.news_analysis_max_tokens,
            stale_running_after_s=settings.news_analysis_stale_running_s,
        )
        synthesizer = NewsSynthesizer(
            resolve_backend=_resolve_backend,
            prompt_version=f"news-synthesis-{settings.prompt_version}",
        )
    else:
        logger.warning("news_analysis_unavailable_no_llm_backend")

    calibration_worker = NewsCalibrationWorker(
        store=store,
        price_at=make_price_at_fetcher(session_factory=session_factory),
        universe=settings.symbol_list,
    )

    return NewsComponents(
        store=store,
        ingest_worker=ingest_worker,
        analysis_worker=analysis_worker,
        calibration_worker=calibration_worker,
        api_context=NewsApiContext(
            store=store,
            analysis_available=analysis_worker is not None,
            max_limit=settings.news_list_max_limit,
            allowed_backends=tuple(registry.available()) if registry is not None else (),
            synthesizer=synthesizer,
            default_backend=registry.default_backend if registry is not None else "",
            analysis_prompt_version=f"news-{settings.prompt_version}",
        ),
        fetcher=fetcher,
    )

"""Unit tests for ingestion transforms + adapters (no network/DB)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from llm_research_svc.ingest.cryptopanic import CryptoPanicAdapter
from llm_research_svc.ingest.narrative_reader import rows_to_candidates
from llm_research_svc.ingest.news_rss import NewsRssAdapter, entry_to_candidate
from llm_research_svc.ingest.normalizer import base_ticker, content_hash, guess_symbols

from platform_events.payloads.research import ResearchEventType

_UNIVERSE = ["BTC-USDT", "ETH-USDT", "SOL-USDT", "ADA-USDT"]


def _row(metric: str, value: float, *, entity_id="solana", source="defillama_unlocks", meta=None):
    return SimpleNamespace(
        source=source,
        entity_id=entity_id,
        metric=metric,
        value=value,
        observed_at=datetime(2026, 7, 1, 12, tzinfo=UTC),
        meta=meta or {},
    )


# --- normalizer -----------------------------------------------------------


def test_base_ticker_and_hash():
    assert base_ticker("BTC-USDT") == "BTC"
    assert content_hash("a", "b") == content_hash("a", "b")
    assert content_hash("a") != content_hash("b")


def test_guess_symbols_matches_whole_words_only():
    assert guess_symbols("BTC breaks out; ETH follows", _UNIVERSE) == ["BTC-USDT", "ETH-USDT"]
    # 'ADAPTED' must not match 'ADA'.
    assert guess_symbols("The protocol ADAPTED quickly", _UNIVERSE) == []


# --- narrative reader -----------------------------------------------------


def test_rows_to_candidates_builds_unlock_candidate():
    rows = [
        _row("unlock_next_ts", 1_780_000_000.0),
        _row("unlock_30d_tokens", 5_000_000.0),
    ]
    cands = rows_to_candidates(rows)
    assert len(cands) == 1
    c = cands[0]
    assert c.event_type_hint is ResearchEventType.TOKEN_UNLOCK
    assert c.symbols == ["SOL-USDT"]  # 'solana' -> SOL-USDT
    assert c.evidence_urls == ["https://defillama.com/unlocks/solana"]
    assert "unlock_30d_tokens" in c.extra
    assert c.source_hashes and c.source_hashes[0]


def test_rows_to_candidates_skips_unmapped_metrics():
    rows = [_row("some_unrelated_metric", 1.0)]
    assert rows_to_candidates(rows) == []


def test_rows_to_candidates_uses_meta_url_when_present():
    rows = [_row("unlock_30d_tokens", 1.0, meta={"url": "https://x.example/u"})]
    cands = rows_to_candidates(rows)
    assert cands[0].evidence_urls == ["https://x.example/u"]


# --- news RSS -------------------------------------------------------------


def test_entry_to_candidate_valid():
    entry = {
        "title": "SOL network halts amid outage",
        "summary": "Validators stalled...",
        "link": "https://news.example/sol-halt",
        "id": "guid-1",
    }
    c = entry_to_candidate(entry, feed_url="https://f", universe=_UNIVERSE, fallback_observed_at=datetime.now(UTC))
    assert c is not None
    assert c.source == "news_rss"
    assert c.evidence_urls == ["https://news.example/sol-halt"]
    assert c.symbols == ["SOL-USDT"]
    assert c.event_type_hint is None


def test_entry_to_candidate_missing_fields_returns_none():
    assert (
        entry_to_candidate({"title": "x"}, feed_url="f", universe=_UNIVERSE, fallback_observed_at=datetime.now(UTC))
        is None
    )
    assert (
        entry_to_candidate(
            {"link": "https://x"}, feed_url="f", universe=_UNIVERSE, fallback_observed_at=datetime.now(UTC)
        )
        is None
    )


async def test_news_rss_adapter_fetch_is_fail_soft_per_feed():
    def parser(url: str):
        if "bad" in url:
            raise RuntimeError("boom")
        return {"entries": [{"title": "BTC ETF approved", "link": "https://n/1", "summary": "s"}]}

    adapter = NewsRssAdapter(rss_urls=["https://good", "https://bad"], universe=_UNIVERSE, parser=parser)
    cands = await adapter.fetch()
    assert len(cands) == 1  # good feed contributed, bad feed skipped
    assert cands[0].symbols == ["BTC-USDT"]


# --- cryptopanic ----------------------------------------------------------


async def test_cryptopanic_disabled_without_key():
    adapter = CryptoPanicAdapter(api_key="", universe=_UNIVERSE)
    assert adapter.enabled is False
    assert await adapter.fetch() == []

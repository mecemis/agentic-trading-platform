"""Per-pair market-analysis tests: models, context math, analyzer, API.

No network / no DB — a MockLLMClient drives the analyzer and fakes stand in
for the context builder, mirroring test_narrative_analysis's approach.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from llm_research_svc.llm.base import LLMClient, MockLLMClient
from llm_research_svc.market_analysis.analyzer import MarketPairAnalyzer, build_fuse_prompt, build_pair_prompt
from llm_research_svc.market_analysis.api import (
    MarketAnalysisContext,
    init_market_analysis_api,
    router,
)
from llm_research_svc.market_analysis.context import (
    Bar,
    PairContext,
    PairContextBuilder,
    PairContextError,
    TimeframeFacts,
    aggregate_bars,
    change_pct_over,
    timeframe_facts,
)
from llm_research_svc.market_analysis.models import (
    RESEARCH_DISCLAIMER,
    MarketPairAnalysis,
    clamp_price_calls,
    market_pair_json_schema,
)
from pydantic import ValidationError

T0 = datetime(2026, 7, 1, 0, 0, tzinfo=UTC)
GEN_AT = datetime(2026, 7, 10, 6, 0, tzinfo=UTC)

PAIR_RESPONSE: dict[str, Any] = {
    "summary": "Consolidating under a well-tested resistance after a strong bounce.",
    "direction": "bullish",
    "confidence": 0.62,
    "horizon": "days",
    "technical_read": "Price above EMA20/50 with RSI 62; the 62.4k support cluster keeps holding.",
    "news_read": "",
    "key_supports": [{"price": 62394.0, "importance": "major", "rationale": "9-touch demand cluster"}],
    "key_resistances": [{"price": 64312.0, "importance": "major", "rationale": "7-touch supply"}],
    "zones": [{"kind": "accumulation", "low": 62300.0, "high": 62700.0, "rationale": "prior demand shelf"}],
    "catalysts": ["ETF inflows"],
    "risks": ["Rejection at the 64.3k supply zone"],
    "invalidation": "A 1d close below 61.9k breaks the higher-low structure.",
}


def _bar(i: int, close: float = 100.0, *, spread: float = 1.0) -> Bar:
    return Bar(
        open_time=T0 + timedelta(hours=i),
        open=close,
        high=close + spread,
        low=close - spread,
        close=close,
        volume=1.0,
    )


def _context(
    last_close: float = 63000.0,
    levels: dict[str, Any] | None = None,
    articles: tuple[dict[str, Any], ...] = (),
    symbol: str = "BTC-USDT",
    exchange: str = "binance",
) -> PairContext:
    tf = TimeframeFacts(
        interval="1h",
        bars=168,
        last_close=last_close,
        change_pct=1.2,
        range_high=64500.0,
        range_low=61500.0,
        atr14=380.0,
        rsi14=62.0,
        ema20=62800.0,
        ema50=62500.0,
    )
    return PairContext(
        symbol=symbol,
        exchange=exchange,
        base_asset=symbol.split("-", 1)[0],
        generated_at=GEN_AT,
        last_close=last_close,
        change_24h_pct=1.2,
        change_7d_pct=3.4,
        change_30d_pct=-2.0,
        timeframes=(tf,),
        levels=levels,
        articles=articles,
    )


def _analyzer(response: dict[str, Any]) -> tuple[MarketPairAnalyzer, MockLLMClient]:
    llm = MockLLMClient(responses=[response])

    async def resolver(requested: str | None) -> tuple[LLMClient, str, str]:
        return llm, "mock-model", requested or "ollama"

    return MarketPairAnalyzer(resolve_backend=resolver), llm


# --- models ------------------------------------------------------------------


def test_schema_forces_supports_resistances_and_risks() -> None:
    schema = market_pair_json_schema()
    for field in ("key_supports", "key_resistances", "risks"):
        assert field in schema["required"]
        assert schema["properties"][field]["minItems"] == 1


def test_model_rejects_trade_instruction_fields() -> None:
    with pytest.raises(ValidationError):
        MarketPairAnalysis.model_validate({**PAIR_RESPONSE, "position_size": 2.0})


def test_clamp_drops_far_levels_and_zones() -> None:
    analysis = MarketPairAnalysis.model_validate(
        {
            **PAIR_RESPONSE,
            "key_supports": [
                {"price": 62394.0, "importance": "major", "rationale": "real"},
                {"price": 1000.0, "importance": "minor", "rationale": "hallucinated"},
            ],
            "zones": [{"kind": "distribution", "low": 200000.0, "high": 210000.0, "rationale": "hallucinated"}],
        }
    )

    clamped = clamp_price_calls(analysis, last_close=63000.0)

    assert [level.price for level in clamped.key_supports] == [62394.0]
    assert clamped.zones == []
    assert clamped.key_resistances == analysis.key_resistances  # in range, untouched


# --- context math -------------------------------------------------------------


def test_aggregate_bars_rolls_1h_into_utc_aligned_4h() -> None:
    bars = [_bar(i, close=100.0 + i) for i in range(8)]

    out = aggregate_bars(bars, hours=4)

    assert len(out) == 2
    assert out[0].open_time == T0
    assert out[0].open == 100.0
    assert out[0].close == 103.0
    assert out[0].high == 104.0  # close 103 + spread 1
    assert out[0].volume == 4.0
    assert out[1].open_time == T0 + timedelta(hours=4)


def test_aggregate_bars_daily_buckets() -> None:
    bars = [_bar(i) for i in range(30)]

    out = aggregate_bars(bars, hours=24)

    assert len(out) == 2
    assert out[0].volume == 24.0
    assert out[1].volume == 6.0


def test_timeframe_facts_change_and_ranges() -> None:
    bars = [_bar(i, close=100.0 + i) for i in range(60)]

    facts = timeframe_facts(bars, interval="1h", change_bars=24)

    assert facts.last_close == 159.0
    assert facts.change_pct == pytest.approx((159.0 - 135.0) / 135.0 * 100.0)
    assert facts.range_high == 160.0
    assert facts.range_low == 99.0
    assert facts.ema20 is not None and facts.rsi14 is not None and facts.atr14 is not None


class _FakeNewsStore:
    async def list_articles(self, **_: Any) -> list[dict[str, Any]]:
        return [
            {"title": "BTC ETF inflows", "publisher": "CoinDesk", "published_at": "2026-07-10", "relevance": "direct"}
        ]


class _EmptyNewsStore:
    async def list_articles(self, **_: Any) -> list[dict[str, Any]]:
        raise RuntimeError("news schema missing")


@pytest.mark.asyncio
async def test_builder_orchestrates_timeframes_levels_and_news(monkeypatch: pytest.MonkeyPatch) -> None:
    builder = PairContextBuilder(
        session_factory=None,  # type: ignore[arg-type] — fetch is stubbed below
        news_store=_FakeNewsStore(),  # type: ignore[arg-type]
        market_data_url="http://mds.test",
    )
    bars = [_bar(i, close=100.0 + 0.01 * i) for i in range(744)]

    async def _fake_bars(**_: Any) -> list[Bar]:
        return bars

    async def _fake_levels(**_: Any) -> dict[str, Any]:
        return {"levels": [], "zones": [], "pivots": None, "bias": None}

    monkeypatch.setattr(builder, "_fetch_hour_bars", _fake_bars)
    monkeypatch.setattr(builder, "_fetch_levels", _fake_levels)

    context = await builder.build(symbol="BTC-USDT", exchange="binance", interval="1h")

    assert context.base_asset == "BTC"
    assert [tf.interval for tf in context.timeframes] == ["1h", "4h", "1d"]
    assert context.change_24h_pct is not None and context.change_30d_pct is not None
    assert context.levels is not None
    assert len(context.articles) == 1


@pytest.mark.asyncio
async def test_builder_rejects_short_history(monkeypatch: pytest.MonkeyPatch) -> None:
    builder = PairContextBuilder(
        session_factory=None,  # type: ignore[arg-type]
        news_store=_FakeNewsStore(),  # type: ignore[arg-type]
        market_data_url="http://mds.test",
    )

    async def _few_bars(**_: Any) -> list[Bar]:
        return [_bar(i) for i in range(10)]

    monkeypatch.setattr(builder, "_fetch_hour_bars", _few_bars)

    with pytest.raises(PairContextError):
        await builder.build(symbol="NEW-USDT", exchange="binance", interval="1h")


@pytest.mark.asyncio
async def test_builder_news_failure_degrades_to_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    builder = PairContextBuilder(
        session_factory=None,  # type: ignore[arg-type]
        news_store=_EmptyNewsStore(),  # type: ignore[arg-type]
        market_data_url="http://mds.test",
    )
    articles = await builder._fetch_articles("BTC-USDT")
    assert articles == []


# --- prompt --------------------------------------------------------------------


def test_prompt_renders_levels_and_news_blocks() -> None:
    levels = {
        "levels": [{"kind": "support", "price": 62394.0, "touches": 9, "strength": 10.0}],
        "zones": [{"kind": "accumulation", "low": 62296.0, "high": 62687.0}],
        "pivots": {
            "period": "day",
            "pp": 62782.6,
            "r1": 63899.3,
            "r2": 64601.5,
            "r3": 65718.2,
            "s1": 62080.4,
            "s2": 60963.7,
            "s3": 60261.5,
        },
        "bias": {"direction": "up", "score": 0.83, "notes": ["EMA20 above EMA50"]},
    }
    article = {
        "title": "BTC ETF inflows hit records",
        "publisher": "CoinDesk",
        "published_at": "2026-07-10T05:00",
        "relevance": "direct",
    }

    prompt = build_pair_prompt(_context(levels=levels, articles=(article,)))

    assert "PAIR: BTC-USDT on binance" in prompt
    assert "support: 62394.00 (touched 9x" in prompt
    assert "accumulation zone: 62296.00–62687.00" in prompt
    assert "floor pivots (day): PP 62782.60" in prompt
    assert "deterministic bias: up" in prompt
    assert "BTC ETF inflows hit records" in prompt
    # No thousands separators anywhere — separators invite misscaled numbers back.
    assert "62,394" not in prompt


def test_prompt_degrades_without_levels_or_news() -> None:
    prompt = build_pair_prompt(_context())
    assert "COMPUTED LEVELS: unavailable" in prompt
    assert "RECENT NEWS: none mapped to BTC." in prompt


# --- analyzer -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_analyze_pair_validates_clamps_and_forces_disclaimer() -> None:
    response = {
        **PAIR_RESPONSE,
        "disclaimer": "model tried to remove this",
        "key_resistances": [
            {"price": 64312.0, "importance": "major", "rationale": "supply"},
            {"price": 640000.0, "importance": "minor", "rationale": "hallucinated 10x level"},
        ],
    }
    analyzer, llm = _analyzer(response)

    analysis, meta = await analyzer.analyze_pair(_context(), requested_backend=None)

    assert analysis.direction.value == "bullish"
    assert analysis.disclaimer == RESEARCH_DISCLAIMER
    assert [level.price for level in analysis.key_resistances] == [64312.0]
    assert meta["backend"] == "ollama"
    assert meta["prompt_version"].startswith("market-pair")
    assert llm.calls[0]["tool_name"] == "assess_pair_setup"


# --- API ------------------------------------------------------------------------


@dataclass
class FakeBuilder:
    context: PairContext | None

    async def build(self, *, symbol: str, exchange: str, interval: str) -> PairContext:
        if self.context is None:
            raise PairContextError(f"no analyzable candle history for {symbol} on {exchange}")
        return self.context


def _client(
    *,
    context: PairContext | None,
    analyzer: MarketPairAnalyzer | None,
    backends: tuple[str, ...] = ("ollama", "anthropic"),
) -> TestClient:
    ctx = MarketAnalysisContext(
        builder=FakeBuilder(context=context),  # type: ignore[arg-type]
        analyzer=analyzer,
        default_backend="ollama",
        allowed_backends=backends,
    )
    init_market_analysis_api(ctx)
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_backends_endpoint() -> None:
    client = _client(context=_context(), analyzer=_analyzer(PAIR_RESPONSE)[0])
    body = client.get("/market-analysis/backends").json()
    assert body == {"backends": ["ollama", "anthropic"], "default": "ollama", "available": True}


def test_analyze_happy_path() -> None:
    client = _client(context=_context(), analyzer=_analyzer(PAIR_RESPONSE)[0])

    resp = client.post("/market-analysis/btc-usdt/analyze")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kind"] == "pair"
    assert body["symbol"] == "BTC-USDT"
    assert body["last_close"] == 63000.0
    assert body["analysis"]["direction"] == "bullish"
    assert body["analysis"]["disclaimer"] == RESEARCH_DISCLAIMER
    assert body["snapshot_generated_at"] == GEN_AT.isoformat()
    assert body["backend"] == "ollama"


def test_analyze_404_without_history() -> None:
    client = _client(context=None, analyzer=_analyzer(PAIR_RESPONSE)[0])
    assert client.post("/market-analysis/NEW-USDT/analyze").status_code == 404


def test_analyze_422_on_bad_symbol_backend_and_interval() -> None:
    client = _client(context=_context(), analyzer=_analyzer(PAIR_RESPONSE)[0])
    assert client.post("/market-analysis/not a pair/analyze").status_code == 422
    assert client.post("/market-analysis/BTC-USDT/analyze", json={"backend": "gpt5"}).status_code == 422
    assert client.post("/market-analysis/BTC-USDT/analyze", json={"interval": "3m"}).status_code == 422


def test_analyze_503_without_analyzer() -> None:
    client = _client(context=_context(), analyzer=None)
    assert client.post("/market-analysis/BTC-USDT/analyze").status_code == 503


def test_analyze_502_on_malformed_llm_output() -> None:
    # A response violating the schema (missing required fields) fails validation
    # inside the analyzer — the API maps that to an actionable 502, not a raw 500.
    client = _client(context=_context(), analyzer=_analyzer({"summary": "broken"})[0])

    resp = client.post("/market-analysis/BTC-USDT/analyze")

    assert resp.status_code == 502
    assert "re-run" in resp.json()["detail"]


# --- fuse -----------------------------------------------------------------------

FUSE_RESPONSE: dict[str, Any] = {
    "direction": "bullish",
    "confidence": 0.66,
    "horizon": "days",
    "rationale": "Technical structure and the news flow point the same way; the indicator bias confirms.",
    "agreements": ["Technical AI and news synthesis are both bullish"],
    "conflicts": [],
}


def test_fuse_prompt_renders_components_and_marks_missing() -> None:
    prompt = build_fuse_prompt(
        symbol="BTC-USDT",
        technical={"direction": "bullish", "confidence": 0.62, "summary": "Holding above EMA50."},
        news=None,
        bias={"direction": "up", "score": 0.83, "notes": ["EMA20 above EMA50"]},
        last_close=63000.0,
    )

    assert "TECHNICAL AI ANALYSIS:" in prompt
    assert "Holding above EMA50." in prompt
    assert "NEWS SYNTHESIS: not available." in prompt
    assert "DETERMINISTIC INDICATOR BIAS:" in prompt
    assert "score (-1..1): 0.83" in prompt
    assert "Last close: 63000.00" in prompt


def test_fuse_happy_path() -> None:
    client = _client(context=_context(), analyzer=_analyzer(FUSE_RESPONSE)[0])

    resp = client.post(
        "/market-analysis/btc-usdt/fuse",
        json={"technical": {"direction": "bullish", "confidence": 0.62}, "bias": {"direction": "up", "score": 0.83}},
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kind"] == "outlook_fuse"
    assert body["symbol"] == "BTC-USDT"
    assert body["components"] == ["technical", "bias"]
    assert body["analysis"]["direction"] == "bullish"
    assert body["analysis"]["disclaimer"] == RESEARCH_DISCLAIMER
    assert body["backend"] == "ollama"


def test_fuse_422_without_components() -> None:
    client = _client(context=_context(), analyzer=_analyzer(FUSE_RESPONSE)[0])
    assert client.post("/market-analysis/BTC-USDT/fuse", json={}).status_code == 422


def test_fuse_502_on_malformed_llm_output() -> None:
    client = _client(context=_context(), analyzer=_analyzer({"direction": "bullish"})[0])

    resp = client.post("/market-analysis/BTC-USDT/fuse", json={"bias": {"direction": "up", "score": 0.5}})

    assert resp.status_code == 502
    assert "re-run" in resp.json()["detail"]


@pytest.mark.unit
class TestEquityPromptVariant:
    """Equities lane E2.7: venue-aware persona, label and prompt version."""

    def test_equity_venue_gets_the_equity_system_prompt(self) -> None:
        from llm_research_svc.market_analysis.analyzer import _system_for

        equity = _system_for("alpaca")
        crypto = _system_for("binance")
        assert "equity technical analyst" in equity
        assert "overnight and weekend gaps" in equity
        assert "no perp funding or open interest" in equity
        assert "crypto technical analyst" in crypto
        assert "funding" not in crypto, (
            "crypto persona never mentions funding either — it has real OI/funding elsewhere"
        )

    def test_shared_advisory_rules_present_in_both(self) -> None:
        from llm_research_svc.market_analysis.analyzer import _system_for

        for exchange in ("alpaca", "binance"):
            system = _system_for(exchange)
            assert "must NOT give buy/sell" in system
            assert "NEVER abbreviated to thousands" in system

    def test_prompt_label_is_stock_for_equities(self) -> None:
        from llm_research_svc.market_analysis.analyzer import build_pair_prompt

        context = _context(symbol="AAPL", exchange="alpaca")
        prompt = build_pair_prompt(context)
        assert prompt.startswith("STOCK: AAPL on alpaca")

        crypto_prompt = build_pair_prompt(_context())
        assert crypto_prompt.startswith("PAIR: BTC-USDT on binance")

    def test_prompt_version_tagged_per_venue(self) -> None:
        from llm_research_svc.market_analysis.analyzer import _prompt_version_for

        assert _prompt_version_for("alpaca", "market-pair-v1") == "market-equity-v1"
        assert _prompt_version_for("binance", "market-pair-v1") == "market-pair-v1"


@pytest.mark.unit
class TestOutputLanguage:
    """i18n P2: TR requests get the Turkish directive + a segmented prompt_version."""

    @pytest.mark.asyncio
    async def test_turkish_request_localizes_system_and_prompt_version(self) -> None:
        analyzer, llm = _analyzer(dict(PAIR_RESPONSE))

        _, meta = await analyzer.analyze_pair(_context(), language="tr")

        assert "TURKISH" in llm.calls[0]["system"]
        assert meta["prompt_version"] == "market-pair-v1-tr"

    @pytest.mark.asyncio
    async def test_english_default_is_unchanged(self) -> None:
        analyzer, llm = _analyzer(dict(PAIR_RESPONSE))

        _, meta = await analyzer.analyze_pair(_context())

        assert "TURKISH" not in llm.calls[0]["system"]
        assert meta["prompt_version"] == "market-pair-v1"

    @pytest.mark.asyncio
    async def test_turkish_equity_read_keeps_the_venue_tag(self) -> None:
        analyzer, _ = _analyzer(dict(PAIR_RESPONSE))

        _, meta = await analyzer.analyze_pair(_context(symbol="AAPL", exchange="alpaca"), language="tr")

        assert meta["prompt_version"] == "market-equity-v1-tr"

    @pytest.mark.asyncio
    async def test_fuse_localizes_system_and_prompt_version(self) -> None:
        analyzer, llm = _analyzer(dict(FUSE_RESPONSE))

        _, meta = await analyzer.fuse_outlook(
            symbol="BTC-USDT", technical=None, news=None, bias={"direction": "up"}, last_close=63000.0, language="tr"
        )

        assert "TURKISH" in llm.calls[0]["system"]
        assert meta["prompt_version"] == "market-pair-v1-tr"

    def test_api_forwards_language_to_the_analyzer(self) -> None:
        analyzer, llm = _analyzer(dict(PAIR_RESPONSE))
        client = _client(context=_context(), analyzer=analyzer)

        resp = client.post("/market-analysis/BTC-USDT/analyze", json={"language": "tr"})

        assert resp.status_code == 200, resp.text
        assert resp.json()["prompt_version"] == "market-pair-v1-tr"
        assert "TURKISH" in llm.calls[0]["system"]

    def test_api_rejects_unknown_language(self) -> None:
        client = _client(context=_context(), analyzer=_analyzer(dict(PAIR_RESPONSE))[0])
        assert client.post("/market-analysis/BTC-USDT/analyze", json={"language": "de"}).status_code == 422


@pytest.mark.unit
class TestElapsedTimeChangeWindows:
    """Headline 24h/7d/30d must measure elapsed time, not bar count.

    Crypto bars are contiguous so both readings agree; equity bars only exist
    during sessions, where "24 bars back" is ~3 trading days.
    """

    def test_contiguous_bars_match_the_bar_count_reading(self) -> None:
        bars = [_bar(i, close=100.0 + i) for i in range(48)]

        assert change_pct_over(bars, hours_back=24) == pytest.approx((147.0 - 123.0) / 123.0 * 100.0)

    def test_session_gaps_do_not_stretch_the_window(self) -> None:
        # 4 sessions of 8 bars (13:00-20:00 UTC), overnight gaps between them.
        bars = [
            Bar(
                open_time=T0 + timedelta(hours=day * 24 + 13 + hour),
                open=100.0,
                high=200.0,
                low=50.0,
                close=100.0 + day * 10.0 + hour,
                volume=1.0,
            )
            for day in range(4)
            for hour in range(8)
        ]

        # Last bar closes 137; the bar one calendar day earlier closes 127.
        assert change_pct_over(bars, hours_back=24) == pytest.approx((137.0 - 127.0) / 127.0 * 100.0)
        # Counting 24 bars back would have reached the first session (close 107).
        assert bars[-25].close == 107.0

    def test_none_when_history_does_not_reach_back(self) -> None:
        bars = [_bar(i, close=100.0 + i) for i in range(5)]

        assert change_pct_over(bars, hours_back=24) is None
        assert change_pct_over([], hours_back=24) is None


@pytest.mark.unit
class TestVenueSymbolGate:
    """The symbol gate follows the venue: AAPL is valid on alpaca, not on binance."""

    def test_equity_ticker_accepted_on_an_equity_venue(self) -> None:
        client = _client(context=_context(symbol="AAPL", exchange="alpaca"), analyzer=_analyzer(PAIR_RESPONSE)[0])

        resp = client.post("/market-analysis/aapl/analyze", json={"exchange": "alpaca"})

        assert resp.status_code == 200, resp.text
        assert resp.json()["symbol"] == "AAPL"
        assert resp.json()["exchange"] == "alpaca"

    def test_equity_ticker_still_rejected_on_a_crypto_venue(self) -> None:
        client = _client(context=_context(), analyzer=_analyzer(PAIR_RESPONSE)[0])

        resp = client.post("/market-analysis/AAPL/analyze", json={"exchange": "binance"})

        assert resp.status_code == 422
        assert "BASE-QUOTE" in resp.json()["detail"]

    def test_pair_rejected_on_an_equity_venue(self) -> None:
        client = _client(context=_context(), analyzer=_analyzer(PAIR_RESPONSE)[0])

        resp = client.post("/market-analysis/BTC-USDT/analyze", json={"exchange": "alpaca"})

        assert resp.status_code == 422
        assert "plain ticker" in resp.json()["detail"]

    def test_fuse_accepts_the_equity_ticker_for_its_venue(self) -> None:
        client = _client(context=_context(symbol="AAPL", exchange="alpaca"), analyzer=_analyzer(FUSE_RESPONSE)[0])

        resp = client.post(
            "/market-analysis/AAPL/fuse", json={"exchange": "alpaca", "bias": {"direction": "up", "score": 0.5}}
        )

        assert resp.status_code == 200, resp.text
        assert resp.json()["symbol"] == "AAPL"

    def test_fuse_without_a_venue_still_requires_a_pair(self) -> None:
        client = _client(context=_context(), analyzer=_analyzer(FUSE_RESPONSE)[0])

        resp = client.post("/market-analysis/AAPL/fuse", json={"bias": {"direction": "up", "score": 0.5}})

        assert resp.status_code == 422

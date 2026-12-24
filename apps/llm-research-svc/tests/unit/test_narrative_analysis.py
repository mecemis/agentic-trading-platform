"""Narrative opportunity-analysis tests: models, analyzer, snapshot, API.

No network / no DB — a MockLLMClient drives the analyzer and a fake reader
stands in for the snapshot store, mirroring test_news_api's approach.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from llm_research_svc.narrative_analysis.analyzer import (
    NarrativeAnalyzer,
    build_market_prompt,
    flow_facts,
    narrative_facts,
    portfolio_facts,
    token_facts,
)
from llm_research_svc.narrative_analysis.api import (
    NarrativeAnalysisContext,
    init_narrative_analysis_api,
    router,
)
from llm_research_svc.narrative_analysis.models import (
    RESEARCH_DISCLAIMER,
    FlowAnalysis,
    MarketAnalysis,
    NarrativeAnalysis,
    PortfolioAnalysis,
    TokenAnalysis,
    market_json_schema,
    narrative_json_schema,
    portfolio_json_schema,
    radar_json_schema,
    token_json_schema,
)
from llm_research_svc.narrative_analysis.snapshot import Snapshot, find_narrative, find_portfolio, find_token
from platform_llm.base import MockLLMClient
from pydantic import ValidationError

TOKEN = {
    "id": "home",
    "symbol": "HOME",
    "name": "Home DeFi",
    "score": 0.874,
    "risk_tier": "high",
    "market_cap": 1.2e8,
    "price": 0.03,
    "features": {
        "momentum_7d": 0.12,
        "fdv_mcap_ratio": 4.2,
        "unlock_risk": 0.6,
        "insider_allocation_pct": 22,
        "smart_money_net_inflow": 350000,
        "smart_money_wallets": 8,
        "dev_commits_4w": 14,
        "liquidity_ratio": 0.08,
    },
    "vc_backers": ["Paradigm", "a16z"],
}

TOKEN_RESPONSE = {
    "summary": "Real usage but heavy overhang.",
    "verdict": "cautious",
    "confidence": 0.55,
    "metrics_read": "Score 0.87 offset by FDV/MC 4.2x and 22% insider allocation.",
    "bull_case": ["Smart money accumulating"],
    "bear_case": ["Unlock overhang"],
    "risk_flags": ["unlock_overhang", "high_fdv_dilution", "insider_heavy"],
}

MARKET_RESPONSE = {
    "market_read": "Risk-on, alt rotation building.",
    "ranking": [
        {"symbol": "HOME", "verdict": "constructive", "rationale": "best score + inflows"},
        {"symbol": "X", "verdict": "neutral", "rationale": "ok"},
        {"symbol": "Y", "verdict": "avoid", "rationale": "unlock cliff"},
    ],
    "top_pick": "HOME",
    "avoid": ["Y"],
    "caveats": ["thin liquidity"],
}

FLOWS = {
    "regime": {
        "risk_state": "risk_on",
        "btc_dominance": 54.2,
        "stablecoin": {"direction": "expanding", "supply": 1.6e11},
    },
    "etf_flows": [
        {
            "id": "us-btc-spot",
            "latest_net_inflow": 3.2e8,
            "direction": "inflow",
            "window_days": 7,
            "window_net_inflow": 1.1e9,
        }
    ],
    "narratives": [
        {
            "id": "ai",
            "name": "AI",
            "direction": "inflow",
            "rotation_score": 0.8,
            "mcap_flow_usd": 4.0e8,
            "mcap_share": 0.12,
            "mcap_share_change": 0.01,
        },
        {
            "id": "memes",
            "name": "Memes",
            "direction": "outflow",
            "rotation_score": -0.6,
            "mcap_flow_usd": -2.0e8,
            "mcap_share": 0.05,
            "mcap_share_change": -0.02,
        },
    ],
}

RADAR = {
    "narratives": [
        {
            "id": "ai",
            "name": "AI",
            "lifecycle": "accelerating",
            "strength": 0.8,
            "momentum": 0.1,
            "acceleration": 0.05,
            "drawdown_from_peak": -0.1,
            "tvl": 1.2e9,
            "market_cap": 5.0e9,
            "volume_24h": 3.0e8,
        },
        {
            "id": "memes",
            "name": "Memes",
            "lifecycle": "exhaustion",
            "strength": 0.3,
            "momentum": -0.2,
            "acceleration": -0.1,
            "drawdown_from_peak": -0.6,
            "tvl": 2.0e7,
            "market_cap": 4.0e8,
            "volume_24h": 9.0e7,
        },
    ]
}

PORTFOLIOS = {
    "portfolios": {
        "balanced": {
            "template": "balanced",
            "as_of": "2026-07-07T00:00:00+00:00",
            "invested": 0.8,
            "positions": [
                {
                    "token_id": "home",
                    "symbol": "HOME",
                    "weight": 0.3,
                    "kind": "core",
                    "risk_tier": "high",
                    "score": 0.87,
                },
                {
                    "token_id": "x",
                    "symbol": "X",
                    "weight": 0.2,
                    "kind": "satellite",
                    "risk_tier": "medium",
                    "score": 0.6,
                },
            ],
        }
    }
}

FLOW_RESPONSE = {
    "regime_read": "Risk-on, alt rotation building.",
    "posture": "risk_on",
    "rotating_into": ["AI"],
    "rotating_out_of": ["Memes"],
    "watch_items": ["ETF flows"],
    "caveats": ["thin data"],
}

RADAR_RESPONSE = {
    "radar_read": "AI leads, memes exhausted.",
    "ranking": [{"name": "AI", "stage": "accelerating", "rationale": "strong + accelerating"}],
    "emerging": ["AI"],
    "fading": ["Memes"],
    "caveats": [],
}

NARRATIVE_RESPONSE = {
    "summary": "Early but increasingly crowded.",
    "stage": "accelerating",
    "confidence": 0.6,
    "metrics_read": "Strength 0.8 with only mild drawdown.",
    "tailwinds": ["strong TVL"],
    "headwinds": ["late entrants"],
    "caveats": [],
}

PORTFOLIOS_RESPONSE = {
    "portfolios_read": "Balanced best fits the regime.",
    "ranking": [{"template": "balanced", "verdict": "balanced", "rationale": "diversified core"}],
    "best_fit": "balanced",
    "caveats": [],
}

PORTFOLIO_RESPONSE = {
    "summary": "Concentrated in a single high-tier core.",
    "verdict": "concentrated",
    "confidence": 0.5,
    "construction_read": "Top weight 30% sits in the high-risk tier.",
    "strengths": ["clear core"],
    "concerns": ["high-tier heavy"],
    "caveats": [],
}


# --- models ----------------------------------------------------------------


def test_token_schema_forces_bull_and_bear_min_items() -> None:
    schema = token_json_schema()
    assert schema["properties"]["bull_case"]["minItems"] == 1
    assert schema["properties"]["bear_case"]["minItems"] == 1
    assert {"bull_case", "bear_case"} <= set(schema["required"])


def test_market_schema_forces_ranking_min_items() -> None:
    assert market_json_schema(min_ranked=3)["properties"]["ranking"]["minItems"] == 3
    # zero => no minItems injected (empty set is valid)
    assert "minItems" not in market_json_schema(min_ranked=0)["properties"]["ranking"]


def test_token_analysis_forbids_trade_instruction_fields() -> None:
    with pytest.raises(ValidationError):
        TokenAnalysis.model_validate({**TOKEN_RESPONSE, "position_size": 0.5})


def test_market_analysis_defaults_disclaimer() -> None:
    assert MarketAnalysis.model_validate(MARKET_RESPONSE).disclaimer == RESEARCH_DISCLAIMER


# --- analyzer --------------------------------------------------------------


def _analyzer(response: dict[str, Any]) -> tuple[NarrativeAnalyzer, MockLLMClient]:
    mock = MockLLMClient(responses=[response])

    async def resolve(requested: str | None, requested_model: str | None):
        return mock, requested_model or "qwen2.5:7b", requested or "ollama"

    return NarrativeAnalyzer(resolve_backend=resolve), mock


@pytest.mark.asyncio
async def test_analyze_token_validates_and_forces_disclaimer() -> None:
    analyzer, mock = _analyzer({**TOKEN_RESPONSE, "disclaimer": "I made this up"})
    analysis, meta = await analyzer.analyze_token(TOKEN)
    assert analysis.verdict.value == "cautious"
    assert analysis.disclaimer == RESEARCH_DISCLAIMER
    assert meta["backend"] == "ollama"
    # the prompt carried the token facts, not free-form
    assert "HOME" in mock.calls[0]["user"]


@pytest.mark.asyncio
@pytest.mark.parametrize("model", [None, "selected-test-model"])
async def test_analyze_token_passes_backend_and_model_override(model: str | None) -> None:
    analyzer, mock = _analyzer(TOKEN_RESPONSE)
    _, meta = await analyzer.analyze_token(TOKEN, requested_backend="anthropic", model_name=model)
    assert meta["backend"] == "anthropic"
    assert meta["model"] == mock.calls[0]["model"] == (model or "qwen2.5:7b")


@pytest.mark.asyncio
async def test_analyze_token_turkish_localizes_system_and_prompt_version() -> None:
    # i18n P2: TR request → Turkish directive + -tr prompt_version.
    analyzer, mock = _analyzer(TOKEN_RESPONSE)
    _, meta = await analyzer.analyze_token(TOKEN, language="tr")
    assert "TURKISH" in mock.calls[0]["system"]
    assert meta["prompt_version"] == "narrative-v1-tr"


@pytest.mark.asyncio
async def test_analyze_flows_turkish_localizes_system_and_prompt_version() -> None:
    analyzer, mock = _analyzer(FLOW_RESPONSE)
    _, meta = await analyzer.analyze_flows(FLOWS, language="tr")
    assert "TURKISH" in mock.calls[0]["system"]
    assert meta["prompt_version"] == "narrative-v1-tr"


@pytest.mark.asyncio
async def test_analyze_market_ranks_and_forces_disclaimer() -> None:
    analyzer, mock = _analyzer(MARKET_RESPONSE)
    analysis, _ = await analyzer.analyze_market([TOKEN, {"symbol": "X"}, {"symbol": "Y"}], FLOWS)
    assert analysis.top_pick == "HOME"
    assert [r.symbol for r in analysis.ranking] == ["HOME", "X", "Y"]
    assert analysis.disclaimer == RESEARCH_DISCLAIMER
    assert "Macro regime: risk_on" in mock.calls[0]["user"]


def test_token_facts_is_human_readable() -> None:
    facts = token_facts(TOKEN)
    assert "Composite score: 0.874" in facts
    assert "Insider allocation: 22" in facts


def test_token_facts_leave_out_developer_stats_from_an_old_snapshot() -> None:
    # CoinGecko stopped sending developer stats and the drill is gone; a stale
    # value left in an older snapshot must not reach the model as current.
    facts = token_facts(TOKEN)
    assert "Dev:" not in facts
    assert "commits" not in facts


def test_market_prompt_handles_missing_flows() -> None:
    assert "Macro regime: unavailable" in build_market_prompt([TOKEN], None)


# --- snapshot --------------------------------------------------------------


def test_find_token_by_id_and_symbol() -> None:
    payload = {"tokens": [TOKEN]}
    assert find_token(payload, "home") is TOKEN
    assert find_token(payload, "HOME") is TOKEN
    assert find_token(payload, "nope") is None


# --- API -------------------------------------------------------------------


_GEN_AT = datetime(2026, 7, 7, tzinfo=UTC)


def _snap(payload: dict[str, Any] | None) -> Snapshot | None:
    return None if payload is None else Snapshot(payload=payload, generated_at=_GEN_AT)


@dataclass
class FakeReader:
    opp: dict[str, Any] | None
    flows: dict[str, Any] | None
    radar_payload: dict[str, Any] | None = None
    portfolios_payload: dict[str, Any] | None = None

    async def opportunities(self) -> Snapshot | None:
        return _snap(self.opp)

    async def capital_flows(self) -> Snapshot | None:
        return _snap(self.flows)

    async def radar(self) -> Snapshot | None:
        return _snap(self.radar_payload)

    async def portfolios(self) -> Snapshot | None:
        return _snap(self.portfolios_payload)


def _client(
    *,
    opp: dict[str, Any] | None = None,
    analyzer: NarrativeAnalyzer | None,
    backends=("ollama", "anthropic"),
    models: dict[str, list[str]] | None = None,
    radar: dict[str, Any] | None = None,
    portfolios: dict[str, Any] | None = None,
) -> TestClient:
    ctx = NarrativeAnalysisContext(
        reader=FakeReader(opp=opp, flows=FLOWS, radar_payload=radar, portfolios_payload=portfolios),  # type: ignore[arg-type]
        analyzer=analyzer,
        default_backend="ollama",
        allowed_backends=tuple(backends),
        models=models or {},
    )
    init_narrative_analysis_api(ctx)
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


@pytest.mark.parametrize("models", [{}, {"ollama": ["qwen2.5:7b", "qwen2.5:14b"]}])
def test_backends_endpoint(models: dict[str, list[str]]) -> None:
    client = _client(opp={"tokens": [TOKEN]}, analyzer=_analyzer(TOKEN_RESPONSE)[0], models=models)
    body = client.get("/narrative-analysis/backends").json()
    assert body == {
        "backends": ["ollama", "anthropic"],
        "models": models,
        "default": "ollama",
        "default_model": None,
        "available": True,
    }


@pytest.mark.parametrize("payload", [None, {"backend": "anthropic", "model": "selected-test-model"}])
def test_token_analyze_happy_path(payload: dict[str, str] | None) -> None:
    analyzer, mock = _analyzer(TOKEN_RESPONSE)
    client = _client(opp={"tokens": [TOKEN]}, analyzer=analyzer)
    resp = client.post("/narrative-analysis/opportunities/home/analyze", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["kind"] == "token"
    assert body["symbol"] == "HOME"
    assert body["analysis"]["verdict"] == "cautious"
    assert body["analysis"]["disclaimer"] == RESEARCH_DISCLAIMER
    assert body["backend"] == (payload or {}).get("backend", "ollama")
    assert body["model"] == mock.calls[0]["model"] == (payload or {}).get("model", "qwen2.5:7b")


def test_token_analyze_unknown_token_404() -> None:
    client = _client(opp={"tokens": [TOKEN]}, analyzer=_analyzer(TOKEN_RESPONSE)[0])
    assert client.post("/narrative-analysis/opportunities/ghost/analyze").status_code == 404


def test_analyze_503_when_no_backend() -> None:
    client = _client(opp={"tokens": [TOKEN]}, analyzer=None)
    assert client.post("/narrative-analysis/opportunities/home/analyze").status_code == 503
    assert client.post("/narrative-analysis/opportunities/analyze").status_code == 503


def test_analyze_422_on_unavailable_backend() -> None:
    client = _client(opp={"tokens": [TOKEN]}, analyzer=_analyzer(TOKEN_RESPONSE)[0])
    resp = client.post("/narrative-analysis/opportunities/home/analyze", json={"backend": "gpt5"})
    assert resp.status_code == 422


def test_market_analyze_happy_path() -> None:
    client = _client(opp={"tokens": [TOKEN, {"symbol": "X"}, {"symbol": "Y"}]}, analyzer=_analyzer(MARKET_RESPONSE)[0])
    resp = client.post("/narrative-analysis/opportunities/analyze")
    assert resp.status_code == 200
    body = resp.json()
    assert body["kind"] == "market"
    assert body["analysis"]["top_pick"] == "HOME"
    assert body["token_count"] == 3


def test_market_analyze_404_when_no_snapshot() -> None:
    client = _client(opp=None, analyzer=_analyzer(MARKET_RESPONSE)[0])
    assert client.post("/narrative-analysis/opportunities/analyze").status_code == 404


# --- new views: models -----------------------------------------------------


def test_new_schemas_force_min_items() -> None:
    assert radar_json_schema(min_ranked=3)["properties"]["ranking"]["minItems"] == 3
    nar = narrative_json_schema()
    assert nar["properties"]["tailwinds"]["minItems"] == 1
    assert nar["properties"]["headwinds"]["minItems"] == 1
    port = portfolio_json_schema()
    assert port["properties"]["strengths"]["minItems"] == 1
    assert port["properties"]["concerns"]["minItems"] == 1


def test_new_analyses_default_disclaimer_and_forbid_extra() -> None:
    assert FlowAnalysis.model_validate(FLOW_RESPONSE).disclaimer == RESEARCH_DISCLAIMER
    assert NarrativeAnalysis.model_validate(NARRATIVE_RESPONSE).disclaimer == RESEARCH_DISCLAIMER
    with pytest.raises(ValidationError):
        PortfolioAnalysis.model_validate({**PORTFOLIO_RESPONSE, "allocation_usd": 1000})


# --- new views: analyzer ---------------------------------------------------


@pytest.mark.asyncio
async def test_analyze_flows_reads_posture_and_forces_disclaimer() -> None:
    analyzer, mock = _analyzer({**FLOW_RESPONSE, "disclaimer": "made up"})
    analysis, meta = await analyzer.analyze_flows(FLOWS)
    assert analysis.posture.value == "risk_on"
    assert analysis.disclaimer == RESEARCH_DISCLAIMER
    # the prompt carried the regime + rotation facts
    assert "MACRO REGIME" in mock.calls[0]["user"]
    assert "AI" in mock.calls[0]["user"]


@pytest.mark.asyncio
async def test_analyze_radar_ranks_narratives() -> None:
    analyzer, mock = _analyzer(RADAR_RESPONSE)
    analysis, _ = await analyzer.analyze_radar(RADAR["narratives"])
    assert [r.name for r in analysis.ranking] == ["AI"]
    assert analysis.disclaimer == RESEARCH_DISCLAIMER
    assert "accelerating" in mock.calls[0]["user"]


@pytest.mark.asyncio
async def test_analyze_narrative_passes_backend_override() -> None:
    analyzer, _ = _analyzer(NARRATIVE_RESPONSE)
    analysis, meta = await analyzer.analyze_narrative(RADAR["narratives"][0], requested_backend="anthropic")
    assert analysis.stage.value == "accelerating"
    assert meta["backend"] == "anthropic"


@pytest.mark.asyncio
async def test_analyze_portfolios_and_single() -> None:
    analyzer, _ = _analyzer(PORTFOLIOS_RESPONSE)
    bulk, _ = await analyzer.analyze_portfolios(PORTFOLIOS["portfolios"])
    assert bulk.best_fit == "balanced"

    analyzer2, mock = _analyzer(PORTFOLIO_RESPONSE)
    single, _ = await analyzer2.analyze_portfolio("balanced", PORTFOLIOS["portfolios"]["balanced"])
    assert single.verdict.value == "concentrated"
    # prompt carried the computed concentration summary
    assert "Top weight" in mock.calls[0]["user"]


def test_flow_and_portfolio_facts_human_readable() -> None:
    assert "BTC dominance: 54.20%" in flow_facts(FLOWS)
    assert "Risk-tier mix:" in portfolio_facts("balanced", PORTFOLIOS["portfolios"]["balanced"])
    assert "Lifecycle stage" in narrative_facts(RADAR["narratives"][0])


# --- new views: snapshot finders -------------------------------------------


def test_find_narrative_by_id_and_name() -> None:
    assert find_narrative(RADAR, "ai")["name"] == "AI"  # type: ignore[index]
    assert find_narrative(RADAR, "Memes")["id"] == "memes"  # type: ignore[index]
    assert find_narrative(RADAR, "nope") is None


def test_find_portfolio_by_template() -> None:
    found = find_portfolio(PORTFOLIOS, "BALANCED")
    assert found is not None and found[0] == "balanced"
    assert find_portfolio(PORTFOLIOS, "ghost") is None


# --- new views: API --------------------------------------------------------


def test_flows_analyze_happy_path() -> None:
    client = _client(analyzer=_analyzer(FLOW_RESPONSE)[0])
    resp = client.post("/narrative-analysis/capital-flows/analyze")
    assert resp.status_code == 200
    body = resp.json()
    assert body["kind"] == "flows"
    assert body["analysis"]["posture"] == "risk_on"


def test_radar_analyze_happy_and_single() -> None:
    client = _client(analyzer=_analyzer(RADAR_RESPONSE)[0], radar=RADAR)
    bulk = client.post("/narrative-analysis/radar/analyze")
    assert bulk.status_code == 200
    assert bulk.json()["kind"] == "radar"
    assert bulk.json()["narrative_count"] == 2

    single_client = _client(analyzer=_analyzer(NARRATIVE_RESPONSE)[0], radar=RADAR)
    single = single_client.post("/narrative-analysis/radar/ai/analyze")
    assert single.status_code == 200
    assert single.json()["kind"] == "narrative"
    assert single.json()["name"] == "AI"


def test_radar_analyze_404s() -> None:
    no_snap = _client(analyzer=_analyzer(RADAR_RESPONSE)[0], radar=None)
    assert no_snap.post("/narrative-analysis/radar/analyze").status_code == 404
    unknown = _client(analyzer=_analyzer(NARRATIVE_RESPONSE)[0], radar=RADAR)
    assert unknown.post("/narrative-analysis/radar/ghost/analyze").status_code == 404


def test_portfolios_analyze_happy_and_single() -> None:
    client = _client(analyzer=_analyzer(PORTFOLIOS_RESPONSE)[0], portfolios=PORTFOLIOS)
    bulk = client.post("/narrative-analysis/portfolios/analyze")
    assert bulk.status_code == 200
    assert bulk.json()["kind"] == "portfolios"
    assert bulk.json()["portfolio_count"] == 1

    single_client = _client(analyzer=_analyzer(PORTFOLIO_RESPONSE)[0], portfolios=PORTFOLIOS)
    single = single_client.post("/narrative-analysis/portfolios/balanced/analyze")
    assert single.status_code == 200
    assert single.json()["kind"] == "portfolio"
    assert single.json()["template"] == "balanced"


def test_portfolios_analyze_404s() -> None:
    no_snap = _client(analyzer=_analyzer(PORTFOLIOS_RESPONSE)[0], portfolios=None)
    assert no_snap.post("/narrative-analysis/portfolios/analyze").status_code == 404
    unknown = _client(analyzer=_analyzer(PORTFOLIO_RESPONSE)[0], portfolios=PORTFOLIOS)
    assert unknown.post("/narrative-analysis/portfolios/ghost/analyze").status_code == 404


def test_new_views_503_when_no_backend() -> None:
    client = _client(analyzer=None, radar=RADAR, portfolios=PORTFOLIOS)
    assert client.post("/narrative-analysis/capital-flows/analyze").status_code == 503
    assert client.post("/narrative-analysis/radar/analyze").status_code == 503
    assert client.post("/narrative-analysis/portfolios/analyze").status_code == 503

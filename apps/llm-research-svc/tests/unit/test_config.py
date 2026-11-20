"""Unit tests for LLMResearchSettings."""

from __future__ import annotations

import pytest
from llm_research_svc.config import LLMResearchSettings


def test_defaults_are_shadow_safe():
    s = LLMResearchSettings()
    # Shadow-only is the hard v1 default; nothing touches the capital path.
    assert s.shadow_only is True
    assert s.enabled is True
    assert s.confidence_min == 0.7
    assert s.classify_model.startswith("claude-")


def test_env_prefix_overrides(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LLM_RESEARCH_CONFIDENCE_MIN", "0.85")
    monkeypatch.setenv("LLM_RESEARCH_SHADOW_ONLY", "false")
    monkeypatch.setenv("LLM_RESEARCH_CLASSIFY_MODEL", "claude-test")
    s = LLMResearchSettings()
    assert s.confidence_min == 0.85
    assert s.shadow_only is False
    assert s.classify_model == "claude-test"


def test_comma_separated_lists_parse():
    s = LLMResearchSettings(
        news_rss_urls=" https://a.example/rss , https://b.example/rss ,",
        symbols="BTC-USDT, ETH-USDT ,",
    )
    assert s.news_rss_url_list == ["https://a.example/rss", "https://b.example/rss"]
    assert s.symbol_list == ["BTC-USDT", "ETH-USDT"]


def test_calibration_defaults():
    s = LLMResearchSettings()
    assert s.outcome_horizon_hours == 24
    assert 0 < s.adverse_move_threshold_pct < 1

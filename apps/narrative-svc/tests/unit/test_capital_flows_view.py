"""Capital-flows dashboard view -- pure serialization of rotation + regime."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from narrative_svc.narrative.flows import NarrativeFlow
from narrative_svc.output.flows import build_capital_flows

_NOW = datetime(2026, 6, 19, tzinfo=UTC)


def _flow(nid: str, rotation: float, direction: str, *, mcap: float = 1e9, flow_usd: float = 1e8) -> NarrativeFlow:
    return NarrativeFlow(
        narrative_id=nid,
        market_cap=mcap,
        mcap_share=0.5,
        mcap_share_change=0.1,
        tvl_share_change=0.0,
        volume_share_change=0.0,
        mcap_flow_usd=flow_usd,
        rotation_score=rotation,
        direction=direction,
    )


@pytest.mark.unit
def test_build_capital_flows_shape() -> None:
    flows = [_flow("ai", 0.9, "inflow"), _flow("gamefi", -0.7, "outflow", flow_usd=-8e7)]
    regime = {"supply": 220e9, "momentum": {"7d": 0.02, "30d": 0.10}, "direction": "expanding"}

    view = build_capital_flows(flows, regime, names={"ai": "AI Agents"}, generated_at=_NOW)

    assert view["generated_at"] == _NOW.isoformat()
    assert view["regime"]["direction"] == "expanding"
    assert view["regime"]["supply"] == 220e9

    rows = view["narratives"]
    assert [r["id"] for r in rows] == ["ai", "gamefi"]  # preserves inflow-first order
    assert rows[0]["name"] == "AI Agents"
    assert rows[1]["name"] == "gamefi"  # falls back to id when no name
    assert rows[0]["direction"] == "inflow"
    assert rows[0]["rotation_score"] == 0.9
    assert rows[1]["mcap_flow_usd"] == -8e7

    assert view["by_direction"]["inflow"] == ["ai"]
    assert view["by_direction"]["outflow"] == ["gamefi"]


@pytest.mark.unit
def test_build_capital_flows_empty() -> None:
    view = build_capital_flows([], {"supply": None, "momentum": {}, "direction": "flat"}, names={}, generated_at=_NOW)
    assert view["narratives"] == []
    assert view["by_direction"] == {}
    assert view["regime"]["direction"] == "flat"

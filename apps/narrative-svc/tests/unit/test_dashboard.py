"""Dashboard output builder -- narrative radar JSON."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from narrative_svc.narrative.metrics import LifecycleStage
from narrative_svc.narrative.tracker import NarrativeSnapshot
from narrative_svc.output import build_narrative_radar

_NOW = datetime(2026, 6, 17, tzinfo=UTC)


def _snap(nid: str, strength: float, stage: LifecycleStage) -> NarrativeSnapshot:
    return NarrativeSnapshot(
        narrative_id=nid,
        name=nid.upper(),
        market_cap=100.0,
        volume_24h=10.0,
        strength=strength,
        momentum=0.1,
        acceleration=0.0,
        drawdown_from_peak=0.0,
        lifecycle=stage,
        as_of=_NOW,
        evidence=[],
    )


@pytest.mark.unit
def test_radar_sorts_by_strength_desc_and_groups_by_stage() -> None:
    snaps = [
        _snap("ai", 0.5, LifecycleStage.ACCELERATING),
        _snap("old", 1.0, LifecycleStage.EXHAUSTION),
    ]

    radar = build_narrative_radar(snaps, generated_at=_NOW)

    assert [n["id"] for n in radar["narratives"]] == ["old", "ai"]
    assert radar["narratives"][0]["lifecycle"] == "exhaustion"
    assert radar["by_stage"]["exhaustion"] == ["old"]
    assert radar["generated_at"] == _NOW.isoformat()
    assert "tvl" in radar["narratives"][0]  # rolled-up narrative TVL (Slice 2c)

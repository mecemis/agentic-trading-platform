"""ETF flow signal -- latest daily net inflow + trailing-window trend per ETF.

Reads the ``etf`` entity series the SoSoValue adapter writes and reduces it to a small
institutional-bid signal: the latest settled daily net inflow, the trailing-window sum,
and a direction. Degrades to neutral / None on thin history rather than lying.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from narrative_svc.models import Observation
from narrative_svc.narrative.etf_flows import etf_flow_signal
from narrative_svc.store import InMemoryFeatureStore

_NOW = datetime(2026, 6, 21, tzinfo=UTC)


def _obs(metric: str, value: float, day: int) -> Observation:
    ts = datetime(2026, 6, day, tzinfo=UTC)
    return Observation(
        source="sosovalue",
        entity_type="etf",
        entity_id="us-btc-spot",
        metric=metric,
        value=value,
        observed_at=ts,
        ingested_at=_NOW,
        meta={},
    )


@pytest.mark.unit
async def test_signal_reports_latest_and_window_sum() -> None:
    store = InMemoryFeatureStore()
    await store.append(
        [
            _obs("etf_net_inflow", 100.0, 17),
            _obs("etf_net_inflow", -30.0, 18),
            _obs("etf_net_inflow", 50.0, 19),  # latest
            _obs("etf_net_assets", 9_999.0, 19),
        ]
    )

    sig = await etf_flow_signal(store, _NOW, etf_id="us-btc-spot", window_days=7)

    assert sig.latest_net_inflow == 50.0
    assert sig.latest_date == "2026-06-19"
    assert sig.window_net_inflow == 120.0  # 100 - 30 + 50
    assert sig.net_assets == 9_999.0
    assert sig.direction == "inflow"  # positive window sum


@pytest.mark.unit
async def test_negative_window_is_outflow() -> None:
    store = InMemoryFeatureStore()
    await store.append([_obs("etf_net_inflow", -200.0, 18), _obs("etf_net_inflow", -50.0, 19)])

    sig = await etf_flow_signal(store, _NOW, etf_id="us-btc-spot", window_days=7)

    assert sig.window_net_inflow == -250.0
    assert sig.direction == "outflow"


@pytest.mark.unit
async def test_old_readings_fall_outside_the_window() -> None:
    store = InMemoryFeatureStore()
    await store.append(
        [
            _obs("etf_net_inflow", 1_000.0, 1),  # 20 days ago -> outside a 7d window
            _obs("etf_net_inflow", 5.0, 19),
        ]
    )

    sig = await etf_flow_signal(store, _NOW, etf_id="us-btc-spot", window_days=7)

    assert sig.window_net_inflow == 5.0  # only the in-window reading counts
    assert sig.latest_net_inflow == 5.0


@pytest.mark.unit
async def test_no_data_degrades_to_neutral() -> None:
    sig = await etf_flow_signal(InMemoryFeatureStore(), _NOW, etf_id="us-eth-spot", window_days=7)

    assert sig.latest_net_inflow is None
    assert sig.window_net_inflow is None
    assert sig.net_assets is None
    assert sig.direction == "neutral"

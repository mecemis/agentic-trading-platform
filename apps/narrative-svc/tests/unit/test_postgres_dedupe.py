"""Batch dedup for the Postgres store.

A token can appear in several drilled narratives in one cycle, producing rows with
identical natural keys (source, type, id, metric, observed_at). Postgres
``ON CONFLICT DO UPDATE`` cannot affect the same row twice in one statement, so the
batch must collapse duplicates (last-wins) before the upsert.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from narrative_svc.store.postgres import _dedupe_by_natural_key

_T = datetime(2026, 6, 21, tzinfo=UTC)


def _row(entity_id: str, value: float, metric: str = "market_cap") -> dict[str, Any]:
    return {
        "source": "coingecko",
        "entity_type": "token",
        "entity_id": entity_id,
        "metric": metric,
        "value": value,
        "observed_at": _T,
        "ingested_at": _T,
        "meta": {},
    }


@pytest.mark.unit
def test_collapses_duplicate_natural_keys_last_wins() -> None:
    rows = [_row("btc", 1.0), _row("btc", 2.0), _row("eth", 3.0)]  # btc twice -> collapse

    out = _dedupe_by_natural_key(rows)

    assert len(out) == 2
    btc = next(r for r in out if r["entity_id"] == "btc")
    assert btc["value"] == 2.0  # last occurrence wins


@pytest.mark.unit
def test_keeps_distinct_metrics_and_entities() -> None:
    rows = [_row("btc", 1.0, "market_cap"), _row("btc", 5.0, "volume_24h"), _row("eth", 3.0)]

    out = _dedupe_by_natural_key(rows)

    assert len(out) == 3  # different metric / entity are distinct natural keys

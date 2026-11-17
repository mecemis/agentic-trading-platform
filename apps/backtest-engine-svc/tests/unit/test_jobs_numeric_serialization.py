"""Regression tests for Decimal→float normalization in ops payloads.

NUMERIC columns come back from asyncpg as Decimal, and FastAPI/pydantic v2
serializes Decimal as a JSON *string* ("337.77259840", "0E-8"). The dashboard
crashed calling ``.toFixed()`` on those — clicking View on a completed
backtest blanked the whole app. Every operator-facing payload must therefore
pass through :func:`normalize_numerics`.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from backtest_engine_svc.jobs.repository import normalize_numerics

pytestmark = pytest.mark.unit


def test_decimals_become_floats_recursively() -> None:
    payload = {
        "net_pnl": Decimal("337.77259840"),
        "short_pnl": Decimal("0E-8"),
        "total_trades": 16,
        "warnings": ["coverage clipped"],
        "trades": [{"pnl": Decimal("-190.89133237"), "seq": 1}],
        "drawdown_curve": [["2025-01-01T00:59:59+00:00", Decimal("0.5")]],
        "nested": {"cost": {"fee_rate_bps": Decimal("10")}},
    }

    out = normalize_numerics(payload)

    assert out["net_pnl"] == pytest.approx(337.7725984)
    assert isinstance(out["net_pnl"], float)
    assert out["short_pnl"] == 0.0
    assert isinstance(out["short_pnl"], float)
    assert out["trades"][0]["pnl"] == pytest.approx(-190.89133237)
    assert out["drawdown_curve"][0][1] == 0.5
    assert out["nested"]["cost"]["fee_rate_bps"] == 10.0
    # Non-numeric values pass through untouched.
    assert out["total_trades"] == 16
    assert out["warnings"] == ["coverage clipped"]


def test_non_container_values_pass_through() -> None:
    assert normalize_numerics(None) is None
    assert normalize_numerics("text") == "text"
    assert normalize_numerics(3.14) == 3.14
    assert normalize_numerics(Decimal("1.5")) == 1.5
